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
  property: ["all.property", "asc"],
  site: ["all.site", "asc"],
  match: ["all.matches", "desc"],
};

const ranges = [
  ["price", "all.price"],
  ["cost_m2", "all.cost_m2"],
  ["m2", "all.m2"],
  ["rooms", "all.rooms"],
  ["first", "all.first_seen"],
];

const columnKeys = [
  "property",
  "address",
  ...ranges.flatMap(([key]) => [key + "_min", key + "_max"]),
];

function columnFilters(params) {
  const filters = {};
  for (const key of columnKeys) {
    const value = params.get(key)?.trim();
    if (!value) continue;
    if (key === "address" || key === "property") filters[key] = value;
    else if (key.startsWith("first_")) {
      const date = new Date(value);
      if (
        /^[1-9]\d{3}-\d{2}-\d{2}$/.test(value) &&
        Number.isFinite(date.getTime()) &&
        date.toISOString().slice(0, 10) === value
      )
        filters[key] = value;
    } else if (Number.isFinite(Number(value)) && Number(value) >= 0)
      filters[key] = Number(value);
  }
  return filters;
}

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
  const extra = columnFilters(params);
  const sort = Object.hasOwn(ALL_SORTS, params.get("sort"))
    ? params.get("sort")
    : "newest";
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
      filters: extra,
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
  const types = new Set();
  let noHood = 0;
  let everything = 0;
  for (const f of facets) {
    if (f.property_type) types.add(f.property_type);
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
    const p = collect();
    if (!p) return;
    if (k === "sort") p.set("dir", ALL_SORTS[v][1]);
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
        { name: key, onchange, "aria-label": t(labelKey) },
        options.map(([v, text]) =>
          el("option", { value: v, selected: v === value }, text),
        ),
      ),
    );
  const active =
    [site, match, extra.property, extra.address].filter(Boolean).length +
    ranges.filter(
      ([key]) => extra[key + "_min"] != null || extra[key + "_max"] != null,
    ).length;
  const reset = () => {
    const p = new URLSearchParams(params);
    for (const key of ["hood", "site", "match", "page", ...columnKeys])
      p.delete(key);
    setParams(p);
  };
  // Sorting or changing the neighborhood also applies edits still in the open panel.
  const collect = () => {
    const form = more.panel.querySelector("form");
    if (!form.reportValidity()) return null;
    const data = new FormData(form);
    for (const [key] of ranges) {
      const low = form.elements.namedItem(key + "_min");
      const high = form.elements.namedItem(key + "_max");
      if (
        !(low instanceof HTMLInputElement) ||
        !(high instanceof HTMLInputElement)
      )
        return null;
      if (low.value && high.value && low.valueAsNumber > high.valueAsNumber) {
        high.setCustomValidity(t("all.invalid_range"));
        high.reportValidity();
        high.setCustomValidity("");
        return null;
      }
    }
    const p = new URLSearchParams(params);
    p.delete("page");
    for (const [k, v] of data) {
      const value = String(v).trim();
      if (value) p.set(k, value);
      else p.delete(k);
    }
    return p;
  };
  const submit = (event) => {
    event.preventDefault();
    const p = collect();
    if (p) setParams(p);
  };
  const input = (key, type, label, placeholder) =>
    el("input", {
      name: key,
      type,
      "aria-label": label,
      placeholder,
      value: extra[key] ?? "",
      min: type === "number" ? 0 : null,
      step: type === "number" ? (key.startsWith("rooms") ? "1" : "any") : null,
    });
  const more = filterPanel(
    "all-filters",
    active,
    active > 0,
    el(
      "form",
      { class: "column-filters", onsubmit: submit },
      select(
        "all.property",
        "property",
        extra.property || "",
        [
          ["", t("all.any")],
          ...[...types]
            .sort((a, b) => a.localeCompare(b))
            .map((type) => [type, type]),
        ],
        null,
      ),
      el(
        "label",
        { class: "inline-field" },
        el("span", {}, t("all.address")),
        input("address", "text", t("all.address"), t("all.address_hint")),
      ),
      select(
        "all.site",
        "site",
        site,
        [
          ["", t("all.any")],
          ...[...sites].sort(([, a], [, b]) => a.localeCompare(b)),
        ],
        null,
      ),
      select(
        "all.matches_search",
        "match",
        match,
        [
          ["", t("all.any")],
          ["yes", t("all.yes")],
          ["no", t("all.no")],
        ],
        null,
      ),
      ranges.map(([key, label]) =>
        el(
          "fieldset",
          { class: "column-range" + (key === "first" ? " dates" : "") },
          el("legend", {}, t(label)),
          ...["min", "max"].map((end, i) => {
            const hint = t(i ? "all.to" : "all.from");
            const control = input(
              key + "_" + end,
              key === "first" ? "date" : "number",
              t(label) + " · " + hint,
              hint,
            );
            return key === "first" ? el("label", {}, hint, control) : control;
          }),
        ),
      ),
      el(
        "div",
        { class: "column-actions" },
        el(
          "button",
          { type: "button", class: "btn", onclick: reset },
          t("all.clear"),
        ),
        el(
          "button",
          { type: "submit", class: "btn btn-primary" },
          t("all.apply"),
        ),
      ),
    ),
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
        { class: "c-label", "data-label": t("all.matches") },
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
            ["neighborhood", "all.neighborhood"],
            ["property", "all.property"],
            ["address", "all.address"],
            ["price", "all.price"],
            ["cost_m2", "all.cost_m2"],
            ["m2", "all.m2"],
            ["rooms", "all.rooms"],
            ["site", "all.site"],
            ["newest", "all.first_seen"],
            ["match", "all.matches"],
          ].map(([key, label], i) => {
            const current = sort === key;
            const next = current
              ? dir === "asc"
                ? "desc"
                : "asc"
              : ALL_SORTS[key][1];
            return el(
              "th",
              {
                scope: "col",
                class: [3, 4, 5, 6].includes(i) ? "num" : "",
                "aria-sort": current
                  ? dir === "asc"
                    ? "ascending"
                    : "descending"
                  : null,
              },
              el(
                "button",
                {
                  type: "button",
                  "data-sort": key,
                  title:
                    t("matches.sort") +
                    " · " +
                    t(
                      next === "asc"
                        ? "matches.ascending"
                        : "matches.descending",
                    ),
                  onclick: () =>
                    current ? update("dir", next) : update("sort", key),
                },
                t(label),
                el(
                  "span",
                  { "aria-hidden": "true" },
                  current ? (dir === "asc" ? "↑" : "↓") : "↕",
                ),
              ),
            );
          }),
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
