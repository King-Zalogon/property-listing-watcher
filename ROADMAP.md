# Roadmap

Status of the in-app control panel and UI work. The core watcher (scraping,
matching, alerting, operational health) is **feature-complete** — see `README.md`.
This file tracks the "operate it from the app, and make it look right" track.

## Done

- **Design system (dark-first, responsive)** — CSS custom-property tokens, dark
  default with a light toggle (remembered, no flash-of-light), responsive layout
  (nav wraps, tables scroll, phone breakpoint). Applied across all pages.
- **In-app control panel:**
  - **Matches** (`/`) — public; the headline view.
  - **Criteria** (`/criteria/`) — edit search criteria with plain-language labels,
    validation (min ≤ max), and a "what changed" confirmation.
  - **Duplicates** (`/duplicates/`) — review pending flags side-by-side, Confirm /
    Not-a-duplicate (human-in-the-loop preserved).
  - **Sites** (`/sites/`) — health + counts, enable/disable toggle.
  - **Settings** (`/settings/`) — read-only view of alert/operational config
    (secrets never shown).
- **Admin access** documented (`createsuperuser`) and regression-tested.

## Deferred (not yet built)

- **Full in-app `add_site`** — URL → live dry-run with progress/timeout/error
  handling → save. Deferred because it triggers live scraping from a web request
  and needs careful UX (long-running request, progress, partial-failure display).
  Today: run `python manage.py add_site <url> --save`, then enable on `/sites/`.
- **Editable alert/operational settings** — make `/settings/` writable, persisting
  thresholds (staleness, FX, notifier choice, heartbeat) to the DB. **The email
  app password stays in `.env` regardless and is never exposed via a web form.**
- **Unified dashboard** — a single landing view combining matches + health +
  recent changes.
- **Onboarding rungs 3–4 live validation** — wrapper induction and the local-LLM
  config author need a genuinely bespoke target site (tracked in Issue #1).

## Out of scope (by project design)

JS-rendered / anti-bot sites (Playwright), multi-user/auth beyond the local
single-user session, any new scraping/matching logic, and `property-radar`
(a separate, unrelated experiment).
