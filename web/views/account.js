import { api, currentEmail } from "../api.js";
import { getLang, setLang, t } from "../i18n.js";
import { el } from "../ui.js";
import { routeSeq, paintRoute, route } from "../runtime.js";
import { renderNewBadge } from "../shell.js";

// ---- account (Issue #164) -------------------------------------------------------------

// The person's own settings, kept in user_state.prefs. More sections land here (language, delete my data).
export async function renderAccount() {
  const seq = routeSeq;
  const [state, owner] = await Promise.all([
    api.userState().catch(() => null),
    api.isOwner().catch(() => false),
  ]);
  const prefs = (state && state.prefs) || {};
  const email = currentEmail() || "";
  const digest = el("input", {
    type: "checkbox",
    id: "pref-digest",
    checked: prefs.digest === true,
  });
  const drops = el("input", {
    type: "checkbox",
    id: "pref-drops",
    checked: prefs.digest_drops !== false,
  });
  const language = el(
    "select",
    {
      id: "pref-lang",
      onchange: async (e) => {
        await setLang(e.target.value);
        try {
          // mirror it in the preferences so another browser starts in the same language
          const fresh = await api.userState().catch(() => null);
          await api.saveVisit({
            prefs: { ...((fresh && fresh.prefs) || {}), lang: e.target.value },
          });
        } catch {
          /* the browser keeps it anyway */
        }
        route();
      },
    },
    [
      ["es", "Español"],
      ["en", "English"],
    ].map(([v, label]) =>
      el("option", { value: v, selected: v === getLang() }, label),
    ),
  );
  const save = el(
    "button",
    { class: "btn btn-primary", type: "submit" },
    t("account.save"),
  );
  const status = el("p", {
    class: "muted kind",
    role: "status",
    id: "account-status",
  });
  const form = el(
    "form",
    {
      class: "card",
      onsubmit: async (e) => {
        e.preventDefault();
        save.disabled = true;
        try {
          // Keep any other preference already stored: only these two keys change.
          const fresh = await api.userState().catch(() => null);
          const merged = {
            ...((fresh && fresh.prefs) || {}),
            digest: digest.checked,
            digest_drops: drops.checked,
          };
          await api.saveVisit({ prefs: merged });
          status.textContent = digest.checked
            ? t("account.saved.on")
            : t("account.saved.off");
        } catch (err) {
          status.textContent = t("account.err", { message: err.message });
        }
        save.disabled = false;
      },
    },
    el("h2", {}, t("account.digest.title")),
    el(
      "p",
      { class: "muted" },
      t("account.digest.body", { email: email || "—" }),
    ),
    el("label", { class: "seen-toggle" }, digest, t("account.digest.on")),
    el("label", { class: "seen-toggle" }, drops, t("account.digest.drops")),
    el("p", {}, save),
    status,
  );
  paintRoute(
    seq,
    el("h1", {}, t("account.title")),
    el("p", { class: "muted" }, t("account.signed", { email: email || "—" })),
    el(
      "section",
      { class: "card" },
      el(
        "label",
        { class: "field", for: "pref-lang" },
        el("span", {}, t("account.lang")),
        language,
      ),
    ),
    form,
    deleteMyDataCard(owner),
    el("p", {}, el("a", { href: "#/welcome" }, t("account.howto"))),
  );
}

// "Delete my data" (Issue #166): members only, after typing a confirmation word. The owner's data mirrors the
// laptop, so for them the card only says where to delete it.
export function deleteMyDataCard(owner) {
  const title = el("h2", {}, t("account.delete.title"));
  if (owner)
    return el(
      "section",
      { class: "card", id: "delete-data" },
      title,
      el("p", { class: "muted" }, t("account.delete.owner")),
    );
  const word = t("account.delete.word");
  const confirmInput = el("input", {
    type: "text",
    id: "delete-confirm",
    autocomplete: "off",
  });
  const button = el(
    "button",
    { class: "btn btn-danger", type: "submit", disabled: true },
    t("account.delete.button"),
  );
  const status = el("p", {
    class: "muted kind",
    role: "status",
    id: "delete-status",
  });
  confirmInput.addEventListener("input", () => {
    button.disabled = confirmInput.value.trim() !== word;
  });
  return el(
    "form",
    {
      class: "card",
      id: "delete-data",
      onsubmit: async (e) => {
        e.preventDefault();
        if (confirmInput.value.trim() !== word) return;
        button.disabled = true;
        try {
          const n = (await api.deleteMyData()) || {};
          status.textContent = t("account.delete.done", {
            searches: n.searches ?? 0,
            triage: n.triage ?? 0,
            matches: n.matches ?? 0,
          });
          confirmInput.value = "";
          renderNewBadge(true);
        } catch (err) {
          status.textContent = t("account.err", { message: err.message });
          button.disabled = false;
        }
      },
    },
    title,
    el("p", { class: "muted" }, t("account.delete.body")),
    el(
      "label",
      { class: "field", for: "delete-confirm" },
      el("span", {}, t("account.delete.confirm", { word })),
      confirmInput,
    ),
    el("p", {}, button),
    status,
  );
}
