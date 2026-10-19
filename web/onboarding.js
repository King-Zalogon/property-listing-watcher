// What a person sees the first time (Issue #163): a welcome that explains the app, a guided first search with
// one-click examples, and what happens next. Spanish by default, English on request (i18n.js).
import { api } from "./api.js";
import { getLang, t } from "./i18n.js";
import { ago, el, fmtDate, mount } from "./ui.js";

// ---- the welcome card (empty Matches / Searches, and the "how it works" page) -----------------------------------

export function welcomeCard() {
  return el(
    "section",
    { class: "card welcome", id: "welcome" },
    el("h2", {}, t("welcome.title")),
    el("p", {}, t("welcome.what")),
    el("p", {}, t("welcome.shared")),
    el("h3", {}, t("welcome.steps")),
    el(
      "ol",
      {},
      [t("welcome.step1"), t("welcome.step2"), t("welcome.step3")].map((s) =>
        el("li", {}, s),
      ),
    ),
    el(
      "p",
      {},
      el(
        "a",
        { class: "btn btn-primary", href: "#/start", id: "welcome-cta" },
        t("welcome.cta"),
      ),
    ),
  );
}

export function renderWelcomePage(main) {
  mount(main, el("h1", {}, t("welcome.title")), welcomeCard());
}

// A one-line reminder on pages that would otherwise look broken to someone with no searches.
export function noSearchBanner() {
  return el(
    "div",
    { class: "banner warn", role: "status", id: "no-search-banner" },
    `${t("banner.nosearch")} `,
    el("a", { href: "#/start" }, t("banner.nosearch.cta")),
  );
}

// ---- the guided first search ----------------------------------------------------------------------------------

const toNumber = (text, label, whole = false) => {
  const clean = String(text || "")
    .trim()
    .replace(/\./g, "")
    .replace(",", ".");
  if (!clean) return null;
  const value = Number(clean);
  if (
    !Number.isFinite(value) ||
    value < 0 ||
    (whole && !Number.isInteger(value))
  ) {
    throw new Error(t("start.err.number", { label }));
  }
  return value;
};
const toList = (text) =>
  String(text || "")
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);

// Neighborhoods that exist in the data, with how many listings each has (from the same facets as All listings).
function neighborhoodCounts(facets) {
  const counts = new Map();
  for (const f of facets)
    if (f.neighborhood)
      counts.set(
        f.neighborhood,
        (counts.get(f.neighborhood) || 0) + Number(f.n),
      );
  return [...counts].sort(([a, x], [b, y]) => y - x || a.localeCompare(b));
}

// `isCurrent` (from the router) is false once a newer navigation has started: then don't paint (Issue #202).
export async function renderStart(main, isCurrent = () => true) {
  const facets = await api.listingFacets().catch(() => []);
  if (!isCurrent()) return;
  const hoods = neighborhoodCounts(facets);

  const error = el("div", { class: "banner bad", role: "alert", hidden: true });
  const field = (id, label, control) =>
    el("label", { class: "field", for: id }, el("span", {}, label), control);
  const input = (id, value = "", attrs = {}) =>
    el("input", { type: "text", id, value, autocomplete: "off", ...attrs });
  const select = (id, options, value) =>
    el(
      "select",
      { id },
      options.map(([v, text]) =>
        el("option", { value: v, selected: v === value }, text),
      ),
    );

  const name = input("first-name", t("start.name.default"), { maxlength: 120 });
  const operation = select(
    "first-operation",
    [
      ["sale", t("start.sale")],
      ["rent", t("start.rent")],
    ],
    "sale",
  );
  const currency = select(
    "first-currency",
    [
      ["USD", "USD"],
      ["ARS", "ARS"],
    ],
    "USD",
  );
  const pmin = input("first-price-min", "", { inputmode: "decimal" });
  const pmax = input("first-price-max", "", { inputmode: "decimal" });
  const mmin = input("first-m2-min", "", { inputmode: "decimal" });
  const rmin = input("first-rooms-min", "", { inputmode: "numeric" });
  const types = input("first-types", "", { placeholder: "Departamento, PH" });

  const boxes = hoods.map(([hood, n]) => {
    const box = el("input", {
      type: "checkbox",
      value: hood,
      "data-hood": hood,
    });
    return el(
      "label",
      { class: "check hood-option", "data-name": hood.toLowerCase() },
      box,
      el("span", {}, `${hood} · ${n}`),
    );
  });
  const filter = el("input", {
    type: "search",
    id: "hood-filter",
    placeholder: t("start.hoods.filter"),
    "aria-label": t("start.hoods.filter"),
    oninput: (e) => {
      const q = e.target.value.trim().toLowerCase();
      for (const b of boxes)
        b.hidden = Boolean(q) && !b.dataset.name.includes(q);
    },
  });
  const hoodList = hoods.length
    ? el(
        "div",
        { class: "hood-list", role: "group", "aria-label": t("start.hoods") },
        boxes,
      )
    : el("p", { class: "muted kind" }, t("start.hoods.none"));

  const fill = (preset) => {
    operation.value = preset.operation;
    currency.value = preset.currency;
    pmin.value = preset.pmin ?? "";
    pmax.value = preset.pmax ?? "";
    mmin.value = preset.mmin ?? "";
    rmin.value = preset.rmin ?? "";
    types.value = preset.types ?? "";
    name.value = preset.label;
  };
  const presets = [
    {
      id: "sale",
      label: t("start.preset.sale"),
      operation: "sale",
      currency: "USD",
      pmax: "120000",
      rmin: "2",
      types: "Departamento",
    },
    {
      id: "nolocal",
      label: t("start.preset.nolocal"),
      operation: "sale",
      currency: "USD",
      types: "-Local, -Cochera, -Fondo de comercio",
    },
    {
      id: "rent",
      label: t("start.preset.rent"),
      operation: "rent",
      currency: "ARS",
      pmax: "1200000",
    },
  ];

  const save = el(
    "button",
    { class: "btn btn-primary", type: "submit", id: "first-save" },
    t("start.save"),
  );
  const fail = (message) => {
    error.textContent = message;
    error.hidden = false;
    save.disabled = false;
  };

  const form = el(
    "form",
    {
      class: "card search-form",
      novalidate: true,
      id: "first-search",
      onsubmit: async (e) => {
        e.preventDefault();
        error.hidden = true;
        save.disabled = true;
        let fields;
        try {
          fields = {
            name: name.value.trim() || t("start.name.default"),
            enabled: true,
            operation_type: operation.value,
            price_currency: currency.value,
            price_min: toNumber(pmin.value, t("start.price_min")),
            price_max: toNumber(pmax.value, t("start.price_max")),
            m2_min: toNumber(mmin.value, t("start.m2_min")),
            rooms_min: toNumber(rmin.value, t("start.rooms_min"), true),
            neighborhoods: boxes
              .map((b) => b.querySelector("input"))
              .filter((i) => i.checked)
              .map((i) => i.value),
            property_types: toList(types.value),
          };
        } catch (err) {
          return fail(err.message);
        }
        if (
          fields.price_min !== null &&
          fields.price_max !== null &&
          fields.price_max < fields.price_min
        ) {
          return fail(t("start.err.range"));
        }
        try {
          await api.createSearch(fields);
        } catch (err) {
          return fail(t("start.err.save", { message: err.message }));
        }
        await renderDone(main);
      },
    },
    el("h2", {}, t("start.title")),
    el("p", { class: "muted" }, t("start.intro")),
    error,
    el(
      "div",
      { class: "preset-row", role: "group", "aria-label": t("start.presets") },
      el("span", { class: "muted kind" }, `${t("start.presets")}: `),
      presets.map((p) =>
        el(
          "button",
          {
            class: "btn btn-small",
            type: "button",
            "data-preset": p.id,
            onclick: () => fill(p),
          },
          p.label,
        ),
      ),
    ),
    el(
      "div",
      { class: "search-grid" },
      field("first-name", t("start.name"), name),
      field("first-operation", t("start.operation"), operation),
      field("first-currency", t("start.currency"), currency),
      field("first-price-min", t("start.price_min"), pmin),
      field("first-price-max", t("start.price_max"), pmax),
      field("first-m2-min", t("start.m2_min"), mmin),
      field("first-rooms-min", t("start.rooms_min"), rmin),
    ),
    el(
      "div",
      { class: "field wide" },
      el("span", {}, t("start.hoods")),
      hoods.length ? filter : null,
      hoodList,
    ),
    el(
      "div",
      { class: "field wide" },
      el("label", { for: "first-types" }, el("span", {}, t("start.types"))),
      types,
      el("span", { class: "muted kind" }, t("start.types.help")),
    ),
    el("div", { class: "search-actions" }, save),
  );
  mount(main, el("h1", {}, t("start.title")), form);
}

async function renderDone(main) {
  const last = await api.lastPush().catch(() => null);
  const synced = last
    ? t("start.done.synced", {
        when: `${ago(last)} (${fmtDate(new Date(last))})`,
      })
    : t("start.done.never");
  mount(
    main,
    el("h1", {}, t("start.done.title")),
    el(
      "section",
      { class: "card", id: "first-done", "data-lang": getLang() },
      el("p", {}, t("start.done.body", { synced })),
      el("p", {}, t("start.done.alerts")),
      el(
        "p",
        {},
        el(
          "a",
          { class: "btn btn-primary", href: "#/" },
          t("start.done.matches"),
        ),
        " ",
        el("a", { class: "btn", href: "#/account" }, t("account.title")),
      ),
    ),
  );
}
