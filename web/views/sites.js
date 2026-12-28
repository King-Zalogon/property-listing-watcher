import { healthLabel, siteHealth, sparkline } from "../health.js";
import { api, currentUserId } from "../api.js";
import { getLocale, localizeStored, t, tn } from "../i18n.js";
import { parsePausedReason } from "../paused-reason.js";
import {
  ago,
  el,
  fmtDate,
  fold,
  num,
  safeUrl,
  sitesNav,
  toast,
} from "../ui.js";
import { parseHash, routeSeq, paintRoute, route } from "../runtime.js";
import { freshnessLine, splitFreshness } from "../listing-ui.js";
import {
  isOpenRun,
  laptopState,
  nextRunAt,
  runErrorMessage,
} from "../run-request.js";

// ---- sites & runs -----------------------------------------------------------------

// "Run now": leaves a request the laptop's poller picks up. The card says whether the laptop is
// alive (it stamps a check-in each poll), the state of the open request and the last result, and
// refreshes itself while a request is open.

export let runCardTimer = null;

export function laptopLine(seen, lastPush = null) {
  const state = laptopState(seen, lastPush);
  if (state === "never") return { text: t("run.never_seen"), warn: true };
  const text = t("run.last_seen", { when: ago(seen) });
  if (state === "poller_down")
    return {
      text: t("run.poller_down", { synced: ago(lastPush), when: ago(seen) }),
      warn: true,
    };
  return state === "asleep"
    ? { text: `${text} ${t("run.asleep")}`, warn: true }
    : { text, warn: false };
}

// Who asked: "you" or "another admin" (the id of the person is never shown).
export function runAsker(req) {
  if (!req || !req.requested_by) return "";
  return t(
    req.requested_by === currentUserId()
      ? "run.requested_by_you"
      : "run.requested_by_admin",
  );
}

export function runStateLine(req) {
  if (!req) return t("run.none");
  if (req.status === "pending")
    return t("run.pending", { asker: runAsker(req) });
  if (req.status === "running")
    return t("run.running", {
      when: ago(req.started_at),
      asker: runAsker(req),
    });
  const when = ago(req.finished_at || req.updated_at);
  return req.status === "done"
    ? t("run.done", {
        when,
        asker: runAsker(req),
        result: localizeStored(req.result) || t("run.done_default"),
      })
    : t("run.failed", {
        when,
        asker: runAsker(req),
        result: localizeStored(req.result) || t("run.failed_default"),
      });
}

export async function runNowCard() {
  const [req, seen, cancelledAt, lastPush] = await Promise.all([
    api.lastRunRequest(),
    api.laptopLastSeen(),
    api.lastCancelledRunAt().catch(() => null),
    api.lastPush().catch(() => null),
  ]);
  const open = isOpenRun(req);
  // A cycle can outlast the 5-minute poll, which then skips its check-ins: while a run is in
  // progress the laptop is obviously alive, so don't warn that it went quiet.
  const laptop =
    req && req.status === "running"
      ? { text: t("run.working"), warn: false }
      : laptopLine(seen, lastPush);
  const waitUntil = open ? null : nextRunAt(req, cancelledAt);
  const button = el(
    "button",
    {
      class: "btn btn-primary",
      type: "button",
      disabled: Boolean(open || waitUntil),
      onclick: async () => {
        button.disabled = true;
        try {
          await api.requestRun();
          toast(t("run.request_success"));
        } catch (err) {
          const [key, values] = runErrorMessage(err);
          toast(t(key, values));
        }
        route();
      },
    },
    t(open ? "run.requested" : "run.request"),
  );
  const state = el(
    "p",
    { class: "run-status", role: "status" },
    runStateLine(req),
  );
  const cancel =
    req && req.status === "pending"
      ? el(
          "button",
          {
            class: "btn btn-small",
            type: "button",
            onclick: async () => {
              try {
                await api.cancelRunRequest(req.id);
                route();
              } catch (err) {
                toast(t("run.could_not_cancel", { message: err.message }));
              }
            },
          },
          t("run.cancel"),
        )
      : null;
  clearTimeout(runCardTimer);
  if (open) {
    runCardTimer = setTimeout(() => {
      if (parseHash().path === "/sites") route();
    }, 10000);
  } else if (waitUntil) {
    // re-enable the button by itself when the gap ends (Issue #213)
    runCardTimer = setTimeout(
      () => {
        if (parseHash().path === "/sites") route();
      },
      waitUntil.getTime() - Date.now() + 1000,
    );
  }
  return el(
    "section",
    { class: "card run-now" },
    el("h2", {}, t("run.title")),
    laptop.warn ? el("div", { class: "banner warn" }, laptop.text) : null,
    state,
    waitUntil
      ? el(
          "p",
          { class: "muted kind", id: "next-run" },
          t("run.next_at", {
            time: waitUntil.toLocaleTimeString(getLocale(), {
              hour: "2-digit",
              minute: "2-digit",
            }),
          }),
        )
      : null,
    el("div", { class: "run-actions" }, button, cancel),
    el(
      "p",
      { class: "kind" },
      laptop.warn ? null : `${laptop.text} `,
      t("run.explanation"),
    ),
  );
}

// A site's name and address as links to the agency's own page (Issue #184). Only http(s) URLs become links.
export function siteLinks(site) {
  const href = safeUrl(site.base_url);
  const host = (site.base_url || "")
    .replace(/^https?:\/\//i, "")
    .replace(/\/+$/, "");
  const link = (text) =>
    href
      ? el(
          "a",
          {
            href,
            target: "_blank",
            rel: "noopener noreferrer",
            title: t("sites.open_host", { host }),
          },
          text,
        )
      : text;
  const sameAsName =
    host.replace(/^www\./, "") === (site.name || "").replace(/^www\./, "");
  return el(
    "div",
    {},
    link(site.name),
    host && !sameAsName ? el("div", { class: "kind" }, link(host)) : null,
  );
}

export async function renderSites() {
  const seq = routeSeq;
  // Members see the list of sites and when the laptop last synced; the Run now card, the paused-site
  // banners and the run history are the admin's (Issue #184), and are not even requested for members.
  const admin = await api.isAdmin();
  const [sites, fresh, runs, proposals, runCard, metrics] = await Promise.all([
    api.sites(),
    freshnessLine(),
    admin ? api.runs() : [],
    admin ? api.proposals() : [],
    admin ? runNowCard() : null,
    admin ? api.siteRunMetrics() : [],
  ]);
  const paused = sites.filter((s) => s.paused);
  const health = siteHealth(metrics);
  const healthCell = (s) => {
    const h = health.get(s.name);
    if (!h) return el("span", { class: "muted" }, "—");
    const chart = sparkline(h.seen);
    const price = h.price.filter((v) => v !== null).slice(-1)[0];
    const label = healthLabel(h.last);
    return el(
      "div",
      { class: "site-health" },
      el(
        "span",
        {
          class: `badge ${label.tone === "ok" ? "badge-ok" : label.tone === "warn" ? "badge-warn" : "badge-bad"}`,
        },
        t(label.key),
      ),
      chart
        ? el(
            "span",
            {
              class: "spark",
              role: "img",
              "aria-label": t("health.spark", {
                n: num(h.runs),
                last: num(h.last.seen),
              }),
            },
            chart,
          )
        : null,
      price !== undefined
        ? el(
            "span",
            { class: "muted kind" },
            t("health.price", { pct: `${num(Math.round(price * 100))}%` }),
          )
        : null,
    );
  };
  const [stale, synced] = splitFreshness(fresh);
  const lastRun = runs[0];
  paintRoute(
    seq,
    el("h1", {}, t("sites.title")),
    sitesNav("#/sites"),
    stale,
    admin ? pausedSummary(paused, proposals) : null,
    el(
      "div",
      { class: "table-wrap" },
      el(
        "table",
        { class: "compact", id: "sites-table" },
        el(
          "thead",
          {},
          el(
            "tr",
            {},
            [
              "sites.site",
              "sites.platform",
              "sites.status",
              "sites.last_run",
              "sites.last_success",
              ...(admin ? ["health.column"] : []),
            ].map((k) => el("th", {}, t(k))),
          ),
        ),
        el(
          "tbody",
          {},
          sites.map((s) =>
            el(
              "tr",
              {},
              el("td", { class: "c-title" }, siteLinks(s)),
              el("td", { class: "c-hide" }, s.platform || "—"),
              el(
                "td",
                { class: "c-value" },
                s.paused
                  ? el("span", { class: "badge badge-bad" }, t("sites.paused"))
                  : s.enabled
                    ? el("span", { class: "badge badge-ok" }, t("sites.on"))
                    : el(
                        "span",
                        { class: "badge badge-muted" },
                        t("sites.off"),
                      ),
              ),
              el(
                "td",
                { class: "c-label", "data-label": t("sites.last_run") },
                ago(s.last_run_at),
              ),
              el(
                "td",
                {
                  // On a phone it only matters when it is not the last run.
                  class:
                    ago(s.last_success_at) === ago(s.last_run_at)
                      ? "c-hide"
                      : "c-label",
                  "data-label": t("sites.last_success"),
                },
                ago(s.last_success_at),
              ),
              admin
                ? el(
                    "td",
                    { class: health.has(s.name) ? "c-wide" : "c-hide" },
                    healthCell(s),
                  )
                : null,
            ),
          ),
        ),
      ),
    ),
    runCard,
    admin
      ? el(
          "div",
          { class: "folds card" },
          fold(
            {
              key: "runs",
              title: t("sites.recent_runs"),
              answer: lastRun
                ? `${t(`sites.run_status.${lastRun.status}`)} · ${ago(lastRun.started_at)}`
                : null,
            },
            runs.length
              ? el(
                  "div",
                  { class: "table-wrap" },
                  el(
                    "table",
                    { class: "compact" },
                    el(
                      "thead",
                      {},
                      el(
                        "tr",
                        {},
                        [
                          "sites.started",
                          "sites.trigger",
                          "sites.status",
                          "sites.summary",
                        ].map((k) => el("th", {}, t(k))),
                      ),
                    ),
                    el(
                      "tbody",
                      {},
                      runs.map((r) =>
                        el(
                          "tr",
                          {},
                          el(
                            "td",
                            { class: "c-title" },
                            `${fmtDate(r.started_at, true)} · ${ago(r.started_at)}`,
                          ),
                          el("td", {}, t(`sites.trigger.${r.trigger}`)),
                          el(
                            "td",
                            { class: "c-value" },
                            el(
                              "span",
                              {
                                class: `badge ${r.status === "ok" ? "badge-ok" : r.status === "failed" ? "badge-bad" : "badge-warn"}`,
                              },
                              t(`sites.run_status.${r.status}`),
                            ),
                          ),
                          el(
                            "td",
                            { class: "c-wide" },
                            localizeStored(r.summary),
                          ),
                        ),
                      ),
                    ),
                  ),
                )
              : el("p", { class: "empty" }, t("sites.no_runs")),
          ),
        )
      : null,
    synced,
  );
}

// Paused because robots.txt forbids the page: no replacement config can change that.
export function isRobotsBlocked(site) {
  return String((site && site.note) || "").includes("RobotsDisallowed");
}

// One warning block for all paused sites: a count, then one line per site.
export function pausedSummary(paused, proposals) {
  if (!paused.length) return null;
  return el(
    "section",
    {
      class: "banner warn",
      id: "paused-sites",
      "aria-labelledby": "paused-sites-title",
    },
    el(
      "strong",
      { id: "paused-sites-title" },
      tn("sites.paused_title", paused.length, { n: num(paused.length) }),
    ),
    el(
      "ul",
      { class: "paused-list" },
      paused.map((s) =>
        pausedItem(
          s,
          proposals.find((p) => p.site_id === s.id),
        ),
      ),
    ),
  );
}

function reasonText(r) {
  switch (r.kind) {
    case "invalid": {
      const fields = r.fields.map((f) => {
        const key = `sites.field.${f}`;
        const label = t(key);
        return label === key ? f : label;
      });
      return t(
        fields.length ? "sites.reason_invalid_fields" : "sites.reason_invalid",
        {
          bad: num(r.bad),
          total: num(r.total),
          fields: fields.join(", "),
        },
      );
    }
    case "http":
      return t("sites.reason_http", { pct: num(r.pct) });
    case "empty":
      return t("sites.reason_empty");
    case "robots":
      return t("sites.reason_robots");
    default:
      return t("sites.reason_generic");
  }
}

// A paused site's banner: what the laptop's generated replacement config
// found, with Apply / Dismiss (recorded here, carried out by the laptop).
export function pausedItem(site, p) {
  const reason = parsePausedReason(site.note);
  const banner = el(
    "li",
    { class: "paused-item" },
    el("div", {}, el("strong", {}, site.name), `: ${reasonText(reason)}`),
    site.note
      ? el(
          "details",
          { class: "paused-tech" },
          el("summary", {}, t("sites.paused_details")),
          el("pre", {}, localizeStored(site.note)),
        )
      : null,
  );
  if (isRobotsBlocked(site)) {
    banner.append(
      el("div", { class: "banner-detail" }, t("sites.robots_blocked")),
    );
    return banner;
  }
  if (!p) {
    banner.append(
      el("div", { class: "banner-detail" }, t("sites.replacement_wait")),
    );
    return banner;
  }
  const known = p.known
    ? t("sites.including_known", {
        found: num(p.found_again),
        known: num(p.known),
      })
    : "";
  const incomplete = p.complete ? "" : t("sites.incomplete");
  banner.append(
    el(
      "div",
      { class: "banner-detail" },
      t(
        p.listings === 1
          ? "sites.replacement_found_one"
          : "sites.replacement_found_many",
        {
          listings: num(p.listings),
          priced: num(p.with_price),
          known,
          incomplete,
        },
      ),
    ),
  );
  const act = (label, decision, cls = "btn btn-small") =>
    el(
      "button",
      {
        class: cls,
        type: "button",
        onclick: async () => {
          try {
            await api.decideProposal(p.id, decision);
            route();
          } catch (err) {
            toast(t("matches.could_not_save", { message: err.message }));
          }
        },
      },
      label,
    );
  banner.append(
    p.decision
      ? el(
          "div",
          { class: "request-decision" },
          el(
            "span",
            {},
            t("sites.decision_done", {
              decision: t(
                p.decision === "apply" ? "sites.apply" : "sites.dismiss",
              ),
            }),
          ),
          act(t("sites.undo"), null),
        )
      : el(
          "div",
          { class: "request-decision" },
          act(t("sites.apply"), "apply", "btn btn-small btn-primary"),
          act(t("sites.dismiss"), "dismiss"),
        ),
  );
  return banner;
}
