import { api } from "../api.js";
import { t } from "../i18n.js";
import { welcomeCard } from "../onboarding.js";
import { el, fold, num, toast } from "../ui.js";
import { routeSeq, paintRoute, route } from "../runtime.js";
import { listText, listValue } from "../shell.js";

// ---- searches (the filters) -------------------------------------------------------

export const OPERATION_OPTIONS = [
  ["sale", "searches.sale"],
  ["rent", "searches.rent"],
];

export const CURRENCY_OPTIONS = [
  ["USD", "USD"],
  ["ARS", "ARS"],
];

export function numberValue(text, label, whole = false) {
  const clean = text.trim().replace(",", ".");
  if (!clean) return null;
  const n = Number(clean);
  if (!Number.isFinite(n) || n < 0 || (whole && !Number.isInteger(n))) {
    throw new Error(
      t("searches.number_error", {
        label,
        whole: whole ? t("searches.whole") : "",
      }),
    );
  }
  return n;
}

// The searches whose form is open: kept while the page redraws, forgotten on save.
const openSearches = new Set();

function rangeText(lo, hi, unit = (v) => v) {
  const has = (v) => v !== null && v !== undefined && v !== "";
  if (has(lo) && has(hi))
    return unit(Number(lo) === Number(hi) ? num(lo) : `${num(lo)}–${num(hi)}`);
  if (has(lo)) return t("searches.from", { value: unit(num(lo)) });
  if (has(hi)) return t("searches.up_to", { value: unit(num(hi)) });
  return null;
}

/** What a search asks for, in one line: "Sale · USD 45,000–80,000 · from 35 m² · Villa Urquiza". */
export function searchSummary(s) {
  return [
    t(s.operation_type === "rent" ? "searches.rent" : "searches.sale"),
    rangeText(s.price_min, s.price_max, (v) => `${s.price_currency} ${v}`),
    rangeText(s.m2_min, s.m2_max, (v) => `${v} m²`),
    rangeText(s.rooms_min, s.rooms_max, (v) =>
      t("matches.rooms", { count: v }),
    ),
    listText(s.neighborhoods) || t("searches.any_barrio"),
    listText(s.property_types),
  ]
    .filter(Boolean)
    .join(" · ");
}

export function searchCard(search) {
  const key = `s${String(search.id).replace("-", "n")}`;
  const error = el("div", { class: "banner bad", role: "alert", hidden: true });
  /** @param {string} name @param {string} label @param {unknown} value @param {Record<string, any>} [options] @returns {[HTMLLabelElement, HTMLInputElement]} */
  const text = (name, label, value, { wide = false, ...attrs } = {}) => {
    const input = el("input", {
      type: "text",
      id: `${key}-${name}`,
      name,
      value: value ?? "",
      autocomplete: "off",
      ...attrs,
    });
    return [
      el(
        "label",
        { class: `field ${wide ? "wide" : ""}`.trim(), for: `${key}-${name}` },
        el("span", {}, label),
        input,
      ),
      input,
    ];
  };
  /** @returns {[HTMLLabelElement, HTMLSelectElement]} */
  const select = (name, label, options, value) => {
    const input = el(
      "select",
      { id: `${key}-${name}`, name },
      options.map(([v, l]) =>
        el("option", { value: v, selected: v === value }, l),
      ),
    );
    return [
      el(
        "label",
        { class: "field", for: `${key}-${name}` },
        el("span", {}, label),
        input,
      ),
      input,
    ];
  };
  const number = (name, label, value) =>
    text(name, label, value ?? "", { inputmode: "decimal" });
  const [nameField, name] = text("name", t("searches.name"), search.name, {
    maxlength: 120,
    wide: true,
  });
  const enabled = el("input", {
    type: "checkbox",
    id: `${key}-enabled`,
    name: "enabled",
    checked: search.enabled,
  });
  const [opField, operation] = select(
    "operation_type",
    t("searches.operation"),
    OPERATION_OPTIONS.map(([v, key]) => [v, t(key)]),
    search.operation_type,
  );
  const [curField, currency] = select(
    "price_currency",
    t("searches.currency"),
    CURRENCY_OPTIONS,
    search.price_currency,
  );
  const [pminField, pmin] = number(
    "price_min",
    t("searches.price_min"),
    search.price_min,
  );
  const [pmaxField, pmax] = number(
    "price_max",
    t("searches.price_max"),
    search.price_max,
  );
  const [mminField, mmin] = number(
    "m2_min",
    t("searches.m2_min"),
    search.m2_min,
  );
  const [mmaxField, mmax] = number(
    "m2_max",
    t("searches.m2_max"),
    search.m2_max,
  );
  const [rminField, rmin] = number(
    "rooms_min",
    t("searches.rooms_min"),
    search.rooms_min,
  );
  const [rmaxField, rmax] = number(
    "rooms_max",
    t("searches.rooms_max"),
    search.rooms_max,
  );
  const [hoodField, hoods] = text(
    "neighborhoods",
    t("searches.neighborhoods"),
    listText(search.neighborhoods),
    { wide: true },
  );
  const [typeField, types] = text(
    "property_types",
    t("searches.types"),
    listText(search.property_types),
    { wide: true },
  );
  const save = el(
    "button",
    { class: "btn btn-primary", type: "submit" },
    t("searches.save"),
  );
  const fail = (message) => {
    error.textContent = message;
    error.hidden = false;
    save.disabled = false;
  };
  const form = el(
    "form",
    {
      class: "search-form",
      novalidate: true,
      onsubmit: async (e) => {
        e.preventDefault();
        error.hidden = true;
        let fields;
        try {
          fields = {
            name: name.value.trim() || t("searches.default_name"),
            enabled: enabled.checked,
            operation_type: operation.value,
            price_currency: currency.value,
            price_min: numberValue(pmin.value, t("searches.price_min")),
            price_max: numberValue(pmax.value, t("searches.price_max")),
            m2_min: numberValue(mmin.value, t("searches.m2_min")),
            m2_max: numberValue(mmax.value, t("searches.m2_max")),
            rooms_min: numberValue(rmin.value, t("searches.rooms_min"), true),
            rooms_max: numberValue(rmax.value, t("searches.rooms_max"), true),
            neighborhoods: listValue(hoods.value),
            property_types: listValue(types.value),
          };
        } catch (err) {
          return fail(err.message);
        }
        for (const [lo, hi, label] of [
          ["price_min", "price_max", t("searches.price_group")],
          ["m2_min", "m2_max", "m²"],
          ["rooms_min", "rooms_max", t("searches.rooms_group")],
        ]) {
          if (
            fields[lo] !== null &&
            fields[hi] !== null &&
            fields[hi] < fields[lo]
          )
            return fail(t("searches.price_error", { label }));
        }
        save.disabled = true;
        try {
          await api.saveSearch(search.id, fields);
          openSearches.delete(search.id);
          toast(t("searches.saved"));
          route();
        } catch (err) {
          fail(t("searches.save_error", { message: err.message }));
        }
      },
    },
    error,
    el(
      "label",
      { class: "check", for: `${key}-enabled` },
      enabled,
      el("span", {}, t("searches.enabled")),
    ),
    el(
      "div",
      { class: "search-grid" },
      nameField,
      opField,
      curField,
      pminField,
      pmaxField,
      mminField,
      mmaxField,
      rminField,
      rmaxField,
      hoodField,
      typeField,
    ),
    el(
      "div",
      { class: "search-actions" },
      save,
      el(
        "button",
        {
          class: "btn",
          type: "button",
          onclick: async () => {
            if (
              !window.confirm(
                t("searches.delete_confirm", { name: search.name }),
              )
            )
              return;
            try {
              await api.deleteSearch(search.id);
              toast(t("searches.deleted"));
              route();
            } catch (err) {
              toast(t("searches.delete_error", { message: err.message }));
            }
          },
        },
        t("searches.delete"),
      ),
    ),
  );
  const row = fold(
    {
      key: "search",
      title: search.name,
      answer: [
        el(
          "span",
          { class: `badge ${search.enabled ? "badge-ok" : "badge-muted"}` },
          t(search.enabled ? "searches.on" : "searches.off"),
        ),
        " ",
        searchSummary(search),
      ],
      open: openSearches.has(search.id),
    },
    form,
  );
  row.addEventListener("toggle", () => {
    if (row.open) openSearches.add(search.id);
    else openSearches.delete(search.id);
  });
  return row;
}

export const MAX_SEARCHES = 10;

// the database enforces the same cap per person (Issue #158)

export async function renderSearches() {
  const seq = routeSeq;
  const searches = await api.searches();
  const full = searches.length >= MAX_SEARCHES;
  const add = el(
    "button",
    {
      class: "btn btn-primary",
      type: "button",
      disabled: full,
      title: full ? t("searches.maximum", { count: num(MAX_SEARCHES) }) : null,
      onclick: async (e) => {
        e.target.disabled = true;
        try {
          // Like the laptop's own panel, a new search starts off so a half-edited one never changes Matches.
          const known = new Set(searches.map((s) => s.id));
          await api.createSearch({
            name: t("searches.new_name"),
            enabled: false,
          });
          for (const s of await api.searches())
            if (!known.has(s.id)) openSearches.add(s.id); // ready to fill in
          toast(t("searches.added"));
          route();
        } catch (err) {
          toast(t("searches.add_error", { message: err.message }));
          e.target.disabled = false;
        }
      },
    },
    t("searches.add"),
  );
  const limitNote = full
    ? el(
        "p",
        { class: "muted", role: "status" },
        t("searches.maximum", { count: num(MAX_SEARCHES) }),
      )
    : null;
  paintRoute(
    seq,
    el("h1", {}, t("searches.title")),
    el("p", { class: "muted" }, t("searches.description")),
    searches.length
      ? el("div", { class: "folds card" }, searches.map(searchCard))
      : welcomeCard(),
    limitNote,
    add,
  );
}
