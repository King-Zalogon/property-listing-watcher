// Spanish / English text for the viewer. Spanish is the default; the choice is kept in this browser
// and mirrored in the person's preferences.
export const LANGS = ["es", "en"];
export const DEFAULT_LANG = "es";
const KEY = "pw.lang";

/** @type {Record<string, Record<string, string>>} */
export const DICT = {};

// Only the active language is fetched (i18n-es.js / i18n-en.js); tests and tools load both with loadLang.
/** @param {string} lang */
export async function loadLang(lang) {
  if (!LANGS.includes(lang) || DICT[lang]) return;
  DICT[lang] = (await import(`./i18n-${lang}.js`)).default;
}
await loadLang(getLang());

export const LOCALES = { es: "es-AR", en: "en-US" };
export function getLocale(lang = getLang()) {
  return LOCALES[lang] || LOCALES[DEFAULT_LANG];
}

export function getLang() {
  try {
    const saved = localStorage.getItem(KEY);
    if (LANGS.includes(saved)) return saved;
  } catch {
    /* storage blocked: the default */
  }
  return DEFAULT_LANG;
}

export function hasChosenLang() {
  try {
    return LANGS.includes(localStorage.getItem(KEY));
  } catch {
    return false;
  }
}

export async function setLang(lang) {
  if (!LANGS.includes(lang)) return;
  await loadLang(lang);
  try {
    localStorage.setItem(KEY, lang);
  } catch {
    /* storage blocked: per page load */
  }
}

// t("start.err.number", { label: "Price" }) -> the text in the current language, with {placeholders} filled.
export function t(key, vars = {}, lang = getLang()) {
  const text = (DICT[lang] && DICT[lang][key]) ?? DICT.en?.[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (_, name) =>
    vars[name] === undefined ? `{${name}}` : String(vars[name]),
  );
}

// Run summaries and parser notes are stored in English by the laptop (data contract unchanged);
// the viewer rewrites the known shapes into the user's language and leaves anything else as is.
/** @type {[RegExp, string, string[]][]} */
const STORED_MESSAGES = [
  [/^Run failed: (.*)$/s, "msg.run_failed", ["error"]],
  [/^Run completed \(no enabled sites\)\.$/, "msg.no_sites", []],
  [/^Covered by a scheduled run\.$/, "msg.covered", []],
  [/^(.+?): skipped \(already paused\)$/, "msg.skipped", ["site"]],
  [/^(.+?): parse anomaly, paused$/, "msg.anomaly", ["site"]],
  [/^(.+?): failed \((.*)\)$/s, "msg.failed", ["site", "error"]],
  [
    /^(.+?): timed out after (\d+)s \(delisting skipped\)$/,
    "msg.timed_out",
    ["site", "secs"],
  ],
  [
    /^(.+?): (\d+) listings checked, (\d+) new, (\d+) price changes$/,
    "msg.checked",
    ["site", "seen", "new", "changes"],
  ],
];

/**
 * Pick the singular (`<key>_one`, count 1) or plural (`<key>_many`, any other count, 0 included) form.
 * Spanish and English share this rule; extra `vars` fill the placeholders and `{count}` is always set.
 * @param {string} key
 * @param {number} count
 * @param {Record<string, string | number>} [vars]
 * @param {string} [lang]
 */
export function tn(key, count, vars = {}, lang = getLang()) {
  return t(
    count === 1 ? `${key}_one` : `${key}_many`,
    { count, ...vars },
    lang,
  );
}

export function localizeStored(text, lang = getLang()) {
  if (!text) return "";
  return text
    .split(" | ")
    .map((part) => {
      let incomplete = false;
      let body = part;
      if (body.endsWith(" (incomplete)")) {
        incomplete = true;
        body = body.slice(0, -" (incomplete)".length);
      }
      for (const [re, key, names] of STORED_MESSAGES) {
        // English is stored as is, except the counts line, which gets its singular forms.
        if (lang === "en" && key !== "msg.checked") continue;
        const m = body.match(re);
        if (!m) continue;
        const vars = {};
        names.forEach((n, i) => (vars[n] = m[i + 1]));
        if (key === "msg.checked") {
          for (const n of ["seen", "new", "changes"])
            vars[`${n}_word`] = tn(
              `msg.checked.${n}`,
              Number(vars[n]),
              {},
              lang,
            );
        }
        return (
          t(key, vars, lang) + (incomplete ? t("msg.incomplete", {}, lang) : "")
        );
      }
      if (lang === "en") return part;
      const np = part.match(
        /^(\d+) of (\d+) cards had a price\W+selector drift\?( Paused until reviewed\.)?$/,
      );
      if (np) {
        return (
          t("msg.no_price", { without: np[1], total: np[2] }, lang) +
          (np[3] ? t("msg.paused_review", {}, lang) : "")
        );
      }
      return part;
    })
    .join(" | ");
}
