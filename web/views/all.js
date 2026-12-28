import { api } from "../api.js";
import { t } from "../i18n.js";
import { noSearchBanner } from "../onboarding.js";
import {
  DEFAULT_PAGE_SIZE,
  PAGE_SIZES,
  pageCount,
  pageWindow,
} from "../pager.js";
import { ago, dec, el, exploreNav, filterPanel, money, num } from "../ui.js";
import { setParams, routeSeq, paintRoute } from "../runtime.js";
import { freshnessLine, splitFreshness } from "../listing-ui.js";

// ---- all listings -------------------------------------------------------------------

export const NO_HOOD = "__none__";

// Server-side sorts (Issue #182): key -> [label, default direction]. The database orders; text sorts use its
// plain collation, and missing values always come last.
export const ALL_SORTS = {
  newest: ["sort.newest", "desc"],
  price: ["sort.price", "asc"],
  cost_m2: ["sort.cost_m2", "asc"],
  vs_area: ["sort.vs_area", "asc"],
  m2: ["sort.m2", "desc"],
  rooms: ["sort.rooms", "asc"],
  neighborhood: ["sort.neighborhood", "asc"],
  address: ["sort.address", "asc"],
};

export const PAGE_SIZE_KEY = "pw.allPageSize";

export function loadPageSize() {
  try {
    const saved = Number(localStorage.getItem(PAGE_SIZE_KEY));
    return PAGE_SIZES.includes(saved) ? saved : DEFAULT_PAGE_SIZE;
  } catch {
    return DEFAULT_PAGE_SIZE;
  }
}

export function savePageSize(size) {
  try {
    localStorage.setItem(PAGE_SIZE_KEY, String(size));
  } catch {
    /* storage blocked: stay per-URL */
  }
}

export let facetsCache = { at: 0, rows: null };

export async function listingFacets() {
  if (!facetsCache.rows || Date.now() - facetsCache.at > 60000) {
    facetsCache = { at: Date.now(), rows: await api.listingFacets() };
  }
  return facetsCache.rows;
}

export async function renderAll(params) {
  const seq = routeSeq;
  const hood = params.get("hood") || "";
  const site = params.get("site") || "";
  const match = ["yes", "no"].includes(params.get("match"))
    ? params.get("match")
    : "";
  const sort = ALL_SORTS[params.get("sort")] ? params.get("sort") : "newest";
  const dir =
    params.get("dir") === "asc" || params.get("dir") === "desc"
      ? params.get("dir")
      : ALL_SORTS[sort][1];
  const size = PAGE_SIZES.includes(Number(params.get("size")))
    ? Number(params.get("size"))
    : loadPageSize();
  const page = Math.max(1, parseInt(params.get("page"), 10) || 1);

  // Only the page asked for crosses the network, plus one small request for the filter lists.
  const [facets, rows, fresh, mine] = await Promise.all([
    listingFacets(),
    api.allListingsPage({
      hood,
      site,
      match,
      sort,
      dir,
      limit: size,
      offset: (page - 1) * size,
    }),
    freshnessLine(),
    api.searches().catch(() => null),
  ]);
  const counts = new Map();
  const sites = new Map();
  let noHood = 0;
  let everything = 0;
  for (const f of facets) {
    const n = Number(f.n);
    everything += n;
    if (f.neighborhood)
      counts.set(f.neighborhood, (counts.get(f.neighborhood) || 0) + n);
    else noHood += n;
    sites.set(String(f.site_id), f.site_name || String(f.site_id));
  }
  const total = rows.length ? Number(rows[0].total) : 0;
  const pages = pageCount(total, size);

  // Changing a filter, the sort or the page size goes back to page 1.
  const update = (k, v) => {
    const p = new URLSearchParams(params);
    p.delete("page");
    if (v === null || v === "") p.delete(k);
    else p.set(k, v);
    setParams(p);
  };
  const goto = (n) => {
    const p = new URLSearchParams(params);
    if (n <= 1) p.delete("page");
    else p.set("page", String(n));
    setParams(p);
    window.scrollTo({ top: 0 });
  };
  const select = (
    labelKey,
    key,
    value,
    options,
    onchange = (e) => update(key, e.target.value),
  ) =>
    el(
      "label",
      { class: `inline-field${key === "hood" ? " full" : ""}` },
      el(
        "span",
        { class: labelKey === "matches.sort" ? "wide-only" : null },
        t(labelKey),
      ),
      el(
        "select",
        { onchange, "aria-label": t(labelKey) },
        options.map(([v, text]) =>
          el("option", { value: v, selected: v === value }, text),
        ),
      ),
    );
  const active = [site, match].filter(Boolean).length;
  const more = filterPanel(
    "all-filters",
    active,
    active > 0,
    select("all.site", "site", site, [
      ["", t("all.any")],
      ...[...sites].sort(([, a], [, b]) => a.localeCompare(b)),
    ]),
    select("all.matches_search", "match", match, [
      ["", t("all.any")],
      ["yes", t("all.yes")],
      ["no", t("all.no")],
    ]),
  );
  const filters = el(
    "div",
    { class: "filter-bar" },
    select("all.neighborhood", "hood", hood, [
      ["", t("all.any")],
      [NO_HOOD, t("all.no_neighborhood", { count: num(noHood) })],
      ...[...counts]
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([n, c]) => [n, `${n} · ${c}`]),
    ]),
    select(
      "matches.sort",
      "sort",
      sort,
      Object.entries(ALL_SORTS).map(([k, [label]]) => [k, t(label)]),
    ),
    el(
      "button",
      {
        type: "button",
        class: "btn sort-dir",
        "aria-label": `${t("matches.sort_direction")}: ${t(dir === "asc" ? "matches.ascending" : "matches.descending")}. ${t("matches.reverse_hint")}`,
        onclick: () => update("dir", dir === "asc" ? "desc" : "asc"),
      },
      dir === "asc" ? "▲" : "▼",
    ),
    more.button,
    more.panel,
  );
  const perPage = select(
    "all.per_page",
    "size",
    String(size),
    PAGE_SIZES.map((n) => [String(n), String(n)]),
    (e) => {
      savePageSize(Number(e.target.value));
      update("size", e.target.value);
    },
  );

  const body = rows.map((r) =>
    el(
      "tr",
      {},
      el(
        "td",
        {},
        r.neighborhood
          ? r.neighborhood
          : el(
              "span",
              {
                class: "badge badge-muted",
                title: t("all.no_neighborhood_title"),
              },
              t("all.none"),
            ),
      ),
      el(
        "td",
        {},
        r.property_type || "—",
        r.status === "reserved"
          ? el("span", { class: "badge badge-reserved" }, t("all.reserved"))
          : null,
      ),
      el(
        "td",
        { class: "c-title" },
        el(
          "a",
          { href: `#/listing/${r.id}` },
          r.address_block || t("common.no_address"),
        ),
      ),
      el(
        "td",
        { class: "num c-value" },
        r.usd_price ? money("USD", r.usd_price) : "—",
      ),
      el(
        "td",
        { class: "num" },
        r.cost_per_m2 ? `USD ${num(r.cost_per_m2)}/m²` : "—",
      ),
      el(
        "td",
        { class: "num c-unit", "data-label": "m²" },
        r.m2 ? dec(r.m2) : "—",
      ),
      el(
        "td",
        { class: "num c-unit", "data-label": t("all.rooms") },
        r.rooms === null ? "—" : num(r.rooms),
      ),
      el("td", {}, r.site_name || ""),
      el("td", {}, ago(r.first_seen)),
      el(
        "td",
        { class: "c-hide" },
        r.is_match ? t("all.yes") : el("span", { class: "muted" }, t("all.no")),
      ),
    ),
  );
  const table = el(
    "div",
    { class: "table-wrap" },
    el(
      "table",
      { class: "compact", id: "all-table" },
      el(
        "thead",
        {},
        el(
          "tr",
          {},
          [
            "all.neighborhood",
            "all.property",
            "all.address",
            "all.price",
            "all.cost_m2",
            "all.m2",
            "all.rooms",
            "all.site",
            "all.first_seen",
            "all.matches",
          ].map((key, i) =>
            el("th", { class: [3, 4, 5, 6].includes(i) ? "num" : "" }, t(key)),
          ),
        ),
      ),
      el("tbody", {}, body),
    ),
  );

  const first = (page - 1) * size + 1;
  const range = el(
    "p",
    { class: "muted kind", id: "all-range" },
    rows.length
      ? t("all.range", {
          first: num(first),
          last: num(first + rows.length - 1),
          total: num(total),
        })
      : "",
  );
  const pageButton = (label, n, extra = {}) =>
    el(
      "button",
      {
        type: "button",
        class: "btn btn-small page-btn",
        ...extra,
        onclick: () => goto(n),
      },
      label,
    );
  const pager = rows.length
    ? el(
        "nav",
        { class: "pager", "aria-label": t("all.pagination"), id: "all-pager" },
        pageButton(t("all.previous"), page - 1, { disabled: page <= 1 }),
        pageWindow(page, pages).map((n) =>
          n === "…"
            ? el("span", { class: "pager-gap", "aria-hidden": "true" }, "…")
            : pageButton(
                String(n),
                n,
                n === page
                  ? {
                      "aria-current": "page",
                      class: "btn btn-small page-btn on",
                    }
                  : {},
              ),
        ),
        pageButton(t("all.next"), page + 1, { disabled: page >= pages }),
        el(
          "span",
          { class: "muted kind pager-count" },
          t("all.page", { page: num(page), pages: num(pages) }),
        ),
        perPage,
      )
    : null;

  const [stale, synced] = splitFreshness(fresh);
  paintRoute(
    seq,
    el("h1", {}, t("all.title")),
    exploreNav("#/all"),
    stale,
    mine && mine.length === 0 ? noSearchBanner() : null,
    everything ? filters : null,
    range,
    rows.length
      ? table
      : el(
          "p",
          { class: "empty" },
          t(
            page > 1
              ? "all.no_page"
              : everything
                ? "all.no_filter_results"
                : "all.empty",
          ),
        ),
    page > 1 && !rows.length
      ? el(
          "p",
          {},
          el(
            "button",
            { class: "btn", type: "button", onclick: () => goto(1) },
            t("all.back_first"),
          ),
        )
      : null,
    pager,
    synced,
  );
}
