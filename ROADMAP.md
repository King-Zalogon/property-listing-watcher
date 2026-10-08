# Roadmap

Status of the in-app control panel and UI work. The core watcher (scraping,
matching, alerting, operational health) is **feature-complete** — see `README.md`.
This file tracks the "operate it from the app, and make it look right" track.

## Done

- **Design system (dark-first, responsive)** — CSS custom-property tokens, dark
  default with a light toggle (remembered, no flash-of-light), responsive layout
  (nav wraps, tables scroll, phone breakpoint). Applied across all pages.
- **In-app control panel:**
  - **Matches** (`/`) — the headline view (login required since Prompt #10).
  - **Criteria** (`/criteria/`) — edit search criteria with plain-language labels,
    validation (min ≤ max), and a "what changed" confirmation.
  - **Duplicates** (`/duplicates/`) — review pending flags side-by-side, Confirm /
    Not-a-duplicate (human-in-the-loop preserved).
  - **Sites** (`/sites/`) — health + counts, enable/disable toggle.
  - **Settings** (`/settings/`) — read-only view of alert/operational config
    (secrets never shown).
- **Admin access** documented (`createsuperuser`) and regression-tested.
- **Run history** (`/runs/`) + "last checked" freshness line / stale warning on
  Matches and Sites; "Run now" reports from the recorded run.
- **Listing page** (`/listing/<id>/`) with price-history chart, change table,
  notes, dismiss/restore and cross-site duplicates.
- **Matches triage**: Open/Dismissed, sort, hide seen, per-search filter, notes,
  "vs area" (cost/m² against the neighborhood median).
- **Multiple saved searches** on the Criteria page (tabs, add/duplicate/delete).
- **Alerts** link to the listing's page in the app (`PW_APP_URL`) and skip
  dismissed listings.
- **Unified landing view**: Matches carries freshness, paused-site banners,
  triage and a "since your last visit" summary (new listings / price drops).
- **Tooling**: `screenshot_ui` (audit + `--compare` visual diff), ruff, CI
  (lint, lock sync, migrations, tests, strict screenshots), uv lock files.

## Deferred (not yet built)

- **Full in-app `add_site`** — URL → live dry-run with progress/timeout/error
  handling → save. Deferred because it triggers live scraping from a web request
  and needs careful UX (long-running request, progress, partial-failure display).
  Today: run `python manage.py add_site <url> --save`, then enable on `/sites/`.
- **Editable alert/operational settings** — make `/settings/` writable, persisting
  thresholds (staleness, FX, notifier choice, heartbeat) to the DB. **The email
  app password stays in `.env` regardless and is never exposed via a web form.**
- **Onboarding rungs 3–4 live validation** — wrapper induction and the local-LLM
  config author need a genuinely bespoke target site (tracked in Issue #1).

## Direction (2026-10-06)

The owner judged the app below a professional bar. Work now follows two epics on GitHub:
#218 (engineering foundation: local verification, data contracts, observability, web
engineering) and #242 (decision-intelligence layer: geocoding, a property identity graph
across agencies, a valuation model with honest intervals, a private market index,
negotiation signals, location and cost/financing, personal ranking, instant push alerts).
Multi-user / SSO / cloud expansion is frozen until the data foundation and coverage are
done. The web viewer is the one product UI; the Django panel is operations-only.

## Out of scope (by project design)

JS-rendered / anti-bot sites (Playwright), multi-user/auth beyond the local
single-user session, any new scraping/matching logic, and `property-radar`
(a separate, unrelated experiment).
