import { api } from "../api.js";
import {
  BUENOS_AIRES,
  VERDICT_COLORS,
  boundsOf,
  locatedRows,
  verdictCounts,
  verdictOf,
} from "../map.js";
import { t } from "../i18n.js";
import { el, exploreNav, num } from "../ui.js";
import { routeSeq, paintRoute } from "../runtime.js";
import { freshnessLine, splitFreshness } from "../listing-ui.js";

// ---- map (Issue #227) ------------------------------------------------------------------------------------------

// Leaflet is needed only on Map; keep its script/style off the initial Matches path.
let leafletLoad;
async function loadLeaflet() {
  if (!leafletLoad) {
    leafletLoad = new Promise((resolve, reject) => {
      const style = document.createElement("link");
      style.rel = "stylesheet";
      style.href = new URL(
        "../vendor/leaflet/leaflet.css",
        import.meta.url,
      ).href;
      // Vendor rules precede our theme overrides, even when loaded on demand.
      document.head.insertBefore(
        style,
        document.querySelector('link[href="styles.css"]'),
      );
      const script = document.createElement("script");
      script.src = new URL(
        "../vendor/leaflet/leaflet.js",
        import.meta.url,
      ).href;
      let remaining = 2;
      const loaded = () => {
        if (--remaining === 0) resolve(undefined);
      };
      script.onload = style.onload = loaded;
      script.onerror = style.onerror = () => {
        leafletLoad = null;
        script.remove();
        style.remove();
        reject(new Error("Map library unavailable"));
      };
      document.head.append(script);
    });
  }
  await leafletLoad;
}

export let activeMap = null;

export async function renderMap(params = new URLSearchParams()) {
  const seq = routeSeq;
  await loadLeaflet();
  if (seq !== routeSeq) return;
  if (activeMap) {
    activeMap.remove();
    activeMap = null;
  }
  const mineOnly = params.get("mine") === "1";
  const [rows, ids, fresh] = await Promise.all([
    api.mapListings(),
    mineOnly ? api.matchIds() : null,
    freshnessLine(),
  ]);
  const mine = ids ? new Set(ids) : null;
  const points = locatedRows(rows).filter((r) => !mine || mine.has(r.id));
  const counts = verdictCounts(points);

  const toggle = el("input", {
    type: "checkbox",
    id: "map-mine",
    checked: mineOnly,
  });
  toggle.addEventListener("change", () => {
    location.hash = toggle.checked ? "#/map?mine=1" : "#/map";
  });
  const box = el("div", {
    id: "map",
    class: "map",
    role: "region",
    "aria-label": t("map.title"),
  });
  const legend = el(
    "ul",
    { class: "map-legend" },
    [
      ["below", "map.below"],
      ["inside", "map.inside"],
      ["above", "map.above"],
      ["none", "map.none"],
    ].map(([band, key]) =>
      el(
        "li",
        {},
        el("span", { class: `swatch ${band}`, "aria-hidden": "true" }),
        t(key, { count: num(counts[band]) }),
      ),
    ),
  );
  const [stale, synced] = splitFreshness(fresh);
  paintRoute(
    seq,
    el("h1", {}, t("map.title")),
    exploreNav("#/map"),
    stale,
    el("label", { class: "check" }, toggle, el("span", {}, t("map.mine"))),
    el(
      "p",
      { class: "muted", id: "map-count" },
      points.length
        ? t("map.count", { count: num(points.length) })
        : t("map.empty"),
    ),
    box,
    legend,
    el("p", { class: "kind" }, t("map.caveat")),
    synced,
  );
  if (!points.length) return;
  if (typeof L === "undefined") {
    box.replaceWith(
      el("p", { class: "banner bad", role: "alert" }, t("map.unavailable")),
    );
    return;
  }
  const map = L.map(box, { zoomControl: true, attributionControl: true });
  activeMap = map;
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    referrerPolicy: "strict-origin-when-cross-origin",
    attribution:
      '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(map);
  for (const r of points) {
    const verdict = verdictOf(r);
    const marker = L.circleMarker([r.lat, r.lon], {
      radius: 8,
      weight: 2,
      color: "#ffffff",
      fillColor: VERDICT_COLORS[verdict],
      fillOpacity: 0.9,
    }).addTo(map);
    marker.bindPopup(mapPopup(r, verdict));
  }
  const bounds = boundsOf(points);
  if (points.length === 1) map.setView(bounds[0], 16);
  else if (bounds) map.fitBounds(bounds, { padding: [24, 24], maxZoom: 16 });
  else map.setView(BUENOS_AIRES, 12);
}

export function mapPopup(r, verdict) {
  const price = r.usd_price
    ? `USD ${num(Math.round(Number(r.usd_price)))}`
    : "—";
  const cost = r.cost_per_m2
    ? ` · USD ${num(Math.round(Number(r.cost_per_m2)))}/m²`
    : "";
  return el(
    "div",
    { class: "map-popup" },
    el("strong", {}, r.address_block || r.neighborhood || `#${r.id}`),
    el(
      "div",
      { class: "muted" },
      [r.neighborhood, r.property_type].filter(Boolean).join(" · "),
    ),
    el("div", {}, `${price}${cost}`),
    el("div", {}, t(`map.verdict.${verdict}`)),
    el("a", { href: `#/listing/${r.id}` }, t("map.open")),
  );
}
