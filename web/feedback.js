// #303: one user's feedback. Text always uses textContent, never HTML.
import { api, ApiError, currentUserId } from "./api.js";
import { getLocale, t } from "./i18n.js";
import { add, el, mount } from "./ui.js";

const drafts = new Map(); // Memory only: never persist potentially private feedback in storage.
let draftUser = null;
let resetTimer = null;
window.addEventListener("hashchange", () => {
  clearTimeout(resetTimer);
});
window.addEventListener("pw-session-change", () => {
  if (currentUserId() !== draftUser) {
    clearTimeout(resetTimer);
    drafts.clear();
    draftUser = null;
  }
  if (!currentUserId() && location.hash.startsWith("#/feedback")) {
    window.dispatchEvent(new Event("hashchange"));
  }
});
function dateTime(value) {
  return new Intl.DateTimeFormat(getLocale(), {
    dateStyle: "medium",
    timeStyle: "short",
    hourCycle: "h23",
    timeZone: "America/Argentina/Buenos_Aires",
  }).format(new Date(value));
}

export async function renderFeedback(main, isCurrent) {
  clearTimeout(resetTimer);
  const user = currentUserId();
  if (draftUser !== user) {
    drafts.clear();
    draftUser = user;
  }
  const draft = drafts.get(user) || { text: "", key: null, sentText: null };
  drafts.set(user, draft);
  const page = el("section", {
    class: "feedback-page",
    "aria-labelledby": "feedback-title",
  });
  const status = el("div", {
    role: "status",
    "aria-live": "polite",
    class: "feedback-status",
  });
  add(
    page,
    el("h1", { id: "feedback-title" }, t("feedback.title")),
    el("p", { class: "muted" }, t("feedback.intro")),
    status,
  );
  if (isCurrent()) mount(main, page);
  const formCard = el("section", {
    class: "card",
    "aria-labelledby": "feedback-form-title",
  });
  const historyCard = el("section", {
    class: "card",
    "aria-labelledby": "feedback-history-title",
  });
  add(page, el("div", { class: "feedback-layout" }, formCard, historyCard));
  let quota = null;
  let offset = 0;
  let historySeq = 0;
  let pending = false;
  const quotaText = el("p", { class: "feedback-quota", role: "status" });
  const resetText = el("p", { class: "muted feedback-reset" });
  const field = el("textarea", {
    id: "feedback-message",
    rows: 7,
    maxlength: 10000,
    "aria-describedby": "feedback-privacy feedback-length",
    required: true,
  });
  field.value = draft.text;
  const lengthText = el("span", { id: "feedback-length", class: "muted" });
  const submit = el(
    "button",
    { type: "submit", class: "btn btn-primary", disabled: true },
    t("feedback.send"),
  );
  const error = el("div", { role: "alert", class: "banner bad", hidden: true });
  const form = el(
    "form",
    {},
    el("label", { for: field.id }, t("feedback.message")),
    field,
    el("p", { id: "feedback-privacy", class: "muted" }, t("feedback.privacy")),
    el("div", { class: "feedback-actions" }, lengthText, submit),
    error,
  );
  add(
    formCard,
    el("h2", { id: "feedback-form-title" }, t("feedback.form_title")),
    quotaText,
    resetText,
    form,
  );
  const history = el("div", { class: "feedback-history" });
  const pager = el("div", { class: "feedback-actions" });
  add(
    historyCard,
    el("h2", { id: "feedback-history-title" }, t("feedback.history")),
    el("p", { class: "muted" }, t("feedback.history_help")),
    history,
    pager,
  );
  function current() {
    return isCurrent() && currentUserId() === user;
  }
  function updateForm() {
    const length = Array.from(field.value.trim()).length;
    lengthText.textContent = t("feedback.length", { count: length });
    submit.disabled =
      pending ||
      !quota ||
      quota.remaining === 0 ||
      length === 0 ||
      length > 5000;
    field.disabled = pending;
    field.setAttribute("aria-invalid", String(length > 5000));
    submit.textContent = t(pending ? "feedback.sending" : "feedback.send");
    form.setAttribute("aria-busy", String(pending));
    if (quota) {
      quotaText.textContent = t(
        quota.remaining === 0 ? "feedback.exhausted" : "feedback.quota",
        { used: quota.used },
      );
      resetText.textContent = t("feedback.reset", {
        time: dateTime(quota.reset_at),
      });
    }
  }
  field.addEventListener("input", () => {
    draft.text = field.value;
    updateForm();
  });
  function showError(key, retry) {
    mount(
      error,
      el("span", {}, t(key)),
      retry &&
        el(
          "button",
          {
            class: "btn btn-small",
            type: "button",
            onclick: async () => {
              try {
                await retry();
              } catch {
                if (current()) showError(key, retry);
              }
            },
          },
          t("feedback.retry"),
        ),
    );
    error.hidden = false;
  }
  async function loadHistory() {
    const seq = ++historySeq;
    history.setAttribute("aria-busy", "true");
    const rows = await api.feedbackPage(offset);
    if (!current() || seq !== historySeq) return;
    mount(history);
    if (!rows.length)
      add(history, el("p", { class: "empty" }, t("feedback.empty")));
    for (const row of rows.slice(0, 20)) {
      add(
        history,
        el(
          "article",
          {
            class: "feedback-item",
            "aria-label": t("feedback.reference", { id: row.id }),
          },
          el(
            "div",
            { class: "feedback-item-header" },
            el("span", { class: "badge" }, t("feedback.state." + row.status)),
            el("time", { datetime: row.created_at }, dateTime(row.created_at)),
          ),
          el("p", { class: "feedback-message" }, row.message),
          el(
            "details",
            {},
            el("summary", {}, t("feedback.details")),
            el(
              "p",
              { class: "muted feedback-reference" },
              t("feedback.reference", { id: row.id }),
            ),
            el(
              "p",
              { class: "muted" },
              t("feedback.updated", { time: dateTime(row.updated_at) }),
            ),
          ),
          (row.feedback_issues || []).map((issue) =>
            el(
              "a",
              {
                href: issue.issue_url,
                target: "_blank",
                rel: "noopener noreferrer",
                class: "feedback-issue",
              },
              t("feedback.issue", { number: issue.issue_number }),
              " · ",
              t(
                issue.state === "open"
                  ? "feedback.issue_open"
                  : "feedback.issue_closed",
              ),
            ),
          ),
        ),
      );
    }
    const move = async (next) => {
      offset = next;
      try {
        await loadHistory();
      } catch {
        if (current()) showError("feedback.load_error", () => move(next));
      }
    };
    mount(
      pager,
      offset > 0 &&
        el(
          "button",
          { class: "btn", type: "button", onclick: () => move(offset - 20) },
          t("feedback.previous"),
        ),
      rows.length > 20 &&
        el(
          "button",
          { class: "btn", type: "button", onclick: () => move(offset + 20) },
          t("feedback.next"),
        ),
    );
    history.setAttribute("aria-busy", "false");
  }
  async function load() {
    status.textContent = t("feedback.loading");
    error.hidden = true;
    try {
      const [newQuota] = await Promise.all([
        api.feedbackQuota(),
        loadHistory(),
      ]);
      if (!current()) return;
      quota = newQuota;
      status.textContent = "";
      updateForm();
      const delay = new Date(quota.reset_at).getTime() - Date.now() + 1000;
      if (delay > 0)
        resetTimer = setTimeout(
          () => {
            if (current()) load();
          },
          Math.min(delay, 2147483647),
        );
    } catch (exc) {
      if (!current()) return;
      if (exc instanceof ApiError && exc.status === 401) {
        status.textContent = "";
        showError("feedback.session_error");
        return;
      }
      status.textContent = "";
      showError("feedback.load_error", load);
    }
  }
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    const message = field.value.trim();
    if (draft.sentText !== message) {
      draft.key = crypto.randomUUID();
      draft.sentText = message;
    }
    pending = true;
    error.hidden = true;
    updateForm();
    try {
      const receipt = await api.submitFeedback(message, draft.key);
      if (!current()) return;
      quota = receipt.quota;
      status.textContent = t("feedback.success", { id: receipt.feedback.id });
      field.value = "";
      draft.text = "";
      draft.key = null;
      draft.sentText = null;
      offset = 0;
      try {
        await loadHistory();
      } catch {
        showError("feedback.history_error", loadHistory);
      }
    } catch (exc) {
      if (!current()) return;
      if (exc.status === 429) {
        try {
          quota = await api.feedbackQuota();
        } catch {
          /* Retry will recheck on the server. */
        }
        showError("feedback.limit_error");
      } else if (exc.status === 401) {
        showError("feedback.session_error");
      } else showError("feedback.send_error");
    } finally {
      pending = false;
      if (current()) {
        updateForm();
        field.focus();
      }
    }
  });
  updateForm();
  await load();
}
