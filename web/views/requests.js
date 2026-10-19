import { api, currentUserId } from "../api.js";
import {
  missingAgencyUrls,
  normalizeAgencyUrl,
  parseAgencyList,
  PUBLIC_AGENCY_LIST_URL,
} from "../agency-list.js";
import { t } from "../i18n.js";
import { ago, el, num, toast } from "../ui.js";
import { routeSeq, paintRoute, route } from "../runtime.js";

// ---- site requests ------------------------------------------------------------------

export const REQUEST_BADGE = {
  pending: "badge-muted",
  processing: "badge-warn",
  onboarded: "badge-ok",
  needs_review: "badge-warn",
  rejected: "badge-muted",
  error: "badge-bad",
};

export const AGENCY_IMPORT_BATCH_SIZE = 50;

export const AGENCY_IMPORT_NOTE =
  "Imported from King-Zalogon/crumpled_paper_thrower agencies.txt";

export const AGENCY_LIST_MAX_CHARS = 1_000_000;

// What the database says when a submission is refused, in plain words (Issue #161).
export function requestError(message) {
  if (/duplicate key|site_requests_one_open_per_url/i.test(message))
    return t("requests.duplicate");
  if (/site_requests_plain_url/i.test(message)) return t("requests.plain_url");
  return message;
}

export async function renderRequests(notice = "", noticeKind = "ok") {
  const seq = routeSeq;
  const [rows, sites, admin] = await Promise.all([
    api.requests(),
    api.sites(),
    api.isAdmin(),
  ]);
  const url = el("input", {
    type: "url",
    id: "req-url",
    required: true,
    placeholder: "https://www.agency.com.ar/",
  });
  const note = el("input", {
    type: "text",
    id: "req-note",
    maxlength: 500,
    placeholder: t("requests.note_placeholder"),
  });
  const submit = el(
    "button",
    { class: "btn btn-primary", type: "submit" },
    t("requests.request"),
  );
  const importStatus = el(
    "p",
    {
      class: `banner ${noticeKind}`,
      role: "status",
      "aria-live": "polite",
      hidden: !notice,
    },
    notice,
  );
  const importButton = el(
    "button",
    {
      class: "btn",
      id: "import-agency-list",
      type: "button",
      onclick: () => importPublicAgencyList(importButton, importStatus),
    },
    t("requests.import_button"),
  );
  const form = el(
    "form",
    {
      class: "card",
      onsubmit: async (e) => {
        e.preventDefault();
        const key = normalizeAgencyUrl(url.value.trim());
        if (!key) return toast(t("requests.invalid_url"));
        const tracked = sites.find(
          (s) => normalizeAgencyUrl(s.base_url) === key,
        );
        if (tracked)
          return toast(t("requests.already_tracked", { site: tracked.name }));
        const open = rows.find(
          (r) =>
            ["pending", "processing"].includes(r.status) &&
            normalizeAgencyUrl(r.url) === key,
        );
        if (open) return toast(t("requests.already_requested"));
        submit.disabled = true;
        try {
          await api.requestSite(url.value.trim(), note.value.trim());
          toast(t("requests.submitted"));
          route();
        } catch (err) {
          toast(
            t("requests.could_not_request", {
              message: requestError(err.message),
            }),
          );
          submit.disabled = false;
        }
      },
    },
    el("h2", {}, t("requests.watch_title")),
    el("p", { class: "muted" }, t("requests.watch_help")),
    el(
      "label",
      { class: "field", for: "req-url" },
      el("span", {}, t("requests.homepage")),
      url,
    ),
    el(
      "label",
      { class: "field", for: "req-note" },
      el("span", {}, t("requests.note")),
      note,
    ),
    submit,
  );
  const importer = el(
    "section",
    { class: "card" },
    el("h2", {}, t("requests.import_title")),
    el("p", { class: "muted" }, t("requests.import_help")),
    importButton,
    importStatus,
  );
  paintRoute(
    seq,
    el("h1", {}, t("requests.title")),
    form,
    importer,
    el("h2", {}, t("requests.list_title")),
    rows.length
      ? el(
          "div",
          { class: "table-wrap" },
          el(
            "table",
            { class: "stack" },
            el(
              "thead",
              {},
              el(
                "tr",
                {},
                [
                  "requests.site",
                  "requests.added",
                  "requests.status",
                  "requests.result",
                  "requests.actions",
                ].map((k) => el("th", {}, t(k))),
              ),
            ),
            el(
              "tbody",
              {},
              rows.map((r) =>
                el(
                  "tr",
                  {},
                  el(
                    "td",
                    { "data-label": t("requests.site") },
                    el("div", {}, r.url, requestOrigin(r)),
                  ),
                  el(
                    "td",
                    { "data-label": t("requests.added") },
                    ago(r.requested_at),
                  ),
                  el(
                    "td",
                    { "data-label": t("requests.status") },
                    el(
                      "span",
                      {
                        class: `badge ${REQUEST_BADGE[r.status] || "badge-muted"}`,
                      },
                      t(`requests.status.${r.status}`),
                    ),
                  ),
                  el(
                    "td",
                    { "data-label": t("requests.result") },
                    r.result || "—",
                  ),
                  el(
                    "td",
                    { "data-label": t("requests.actions") },
                    requestActions(r, admin),
                  ),
                ),
              ),
            ),
          ),
        )
      : el("p", { class: "empty" }, t("requests.empty")),
  );
}

export async function importPublicAgencyList(button, status) {
  const label = button.textContent;
  button.disabled = true;
  button.textContent = t("requests.importing");
  status.hidden = false;
  status.className = "banner";
  status.textContent = t("requests.fetching");

  let queued = 0;
  let totalMissing = 0;
  let skipped;
  let invalid;
  let duplicates;

  try {
    const response = await fetch(PUBLIC_AGENCY_LIST_URL, { cache: "no-store" });
    if (!response.ok)
      throw new Error(t("requests.http_error", { status: response.status }));
    const body = await response.text();
    if (body.length > AGENCY_LIST_MAX_CHARS)
      throw new Error(t("requests.list_too_large"));

    const parsed = parseAgencyList(body);
    invalid = parsed.invalid;
    duplicates = parsed.duplicates;
    if (!parsed.urls.length) {
      const message = parsed.invalid
        ? t("requests.no_usable", {
            count: num(parsed.invalid),
            line: t(
              parsed.invalid === 1 ? "requests.line_one" : "requests.line_many",
            ),
          })
        : t("requests.list_empty");
      await refreshRequestPage(
        message,
        parsed.invalid ? "bad" : "warn",
        status,
      );
      return;
    }
    const [sites, existingRequestUrls] = await Promise.all([
      api.sites(),
      api.allSiteRequestUrls(),
    ]);
    const missing = missingAgencyUrls(
      parsed.urls,
      sites.map((site) => site.base_url),
      existingRequestUrls,
    );
    totalMissing = missing.length;
    skipped = parsed.urls.length - totalMissing;

    if (!missing.length) {
      const message = t("requests.no_new", {
        skipped: num(skipped),
        duplicates: num(duplicates),
        invalid: num(invalid),
        duplicate_line: t(
          duplicates === 1 ? "requests.line_one" : "requests.line_many",
        ),
        invalid_line: t(
          invalid === 1 ? "requests.line_one" : "requests.line_many",
        ),
      });
      await refreshRequestPage(message, "ok", status);
      return;
    }

    for (
      let offset = 0;
      offset < missing.length;
      offset += AGENCY_IMPORT_BATCH_SIZE
    ) {
      const batch = missing.slice(offset, offset + AGENCY_IMPORT_BATCH_SIZE);
      status.textContent = t("requests.queueing", {
        queued: num(queued),
        total: num(totalMissing),
      });
      await api.requestSites(
        batch.map((url) => ({ url, note: AGENCY_IMPORT_NOTE })),
      );
      queued += batch.length;
    }

    const message = t("requests.queued", {
      queued: num(queued),
      skipped: num(skipped),
      duplicates: num(duplicates),
      invalid: num(invalid),
      duplicate_line: t(
        duplicates === 1 ? "requests.line_one" : "requests.line_many",
      ),
      invalid_line: t(
        invalid === 1 ? "requests.line_one" : "requests.line_many",
      ),
    });
    await refreshRequestPage(message, "ok", status);
  } catch (error) {
    const message = queued
      ? t("requests.partial", {
          queued: num(queued),
          total: num(totalMissing),
          message: error.message,
        })
      : t("requests.import_failed", { message: error.message });
    await refreshRequestPage(message, "bad", status);
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

export async function refreshRequestPage(message, kind, status) {
  try {
    await renderRequests(message, kind);
  } catch {
    status.hidden = false;
    status.className = `banner ${kind}`;
    status.textContent = message;
  }
}

// Web requests show the user's note; the laptop's roster sweep adds the
// agencies it couldn't decide on by itself.
export function requestOrigin(r) {
  if (r.source === "roster")
    return el("div", { class: "kind" }, t("requests.found_roster"));
  const mine = r.requested_by && r.requested_by === currentUserId();
  return [
    mine ? el("div", { class: "kind" }, t("requests.by_you")) : null,
    r.note ? el("div", { class: "kind" }, r.note) : null,
  ];
}

export function requestActions(r, admin) {
  const act = (label, fn, cls = "btn btn-small") =>
    el(
      "button",
      {
        class: cls,
        type: "button",
        onclick: async () => {
          try {
            await fn();
            route();
          } catch (err) {
            toast(t("requests.could_not_save", { message: err.message }));
          }
        },
      },
      label,
    );
  if (r.status === "pending") {
    return admin || (r.requested_by && r.requested_by === currentUserId())
      ? act(t("requests.withdraw"), () => api.withdrawRequest(r.id))
      : null;
  }
  if (r.status !== "needs_review") return null;
  if (!admin) return el("span", { class: "kind" }, t("requests.waiting_owner"));
  if (r.decision) {
    return el(
      "div",
      { class: "request-decision" },
      el(
        "span",
        { class: "kind" },
        t(
          r.decision === "approve"
            ? "requests.approved_next"
            : "requests.rejected_next",
        ),
      ),
      act(t("requests.undo"), () => api.decideRequest(r.id, null)),
    );
  }
  return el(
    "div",
    { class: "request-decision" },
    act(
      t("requests.approve"),
      () => api.decideRequest(r.id, "approve"),
      "btn btn-small btn-primary",
    ),
    act(t("requests.reject"), () => api.decideRequest(r.id, "reject")),
  );
}
