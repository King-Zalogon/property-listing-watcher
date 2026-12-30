# CLAUDE.md

Local, single-user Django app that crawls Argentine real-estate agency sites
and surfaces listings matching the user's criteria. The user runs it on native
Windows in the project's own `.venv` (README "Setup"; `_env_locate.bat` falls back to a
`property-watcher` conda env); cloud sessions install deps via
`.claude/hooks/session-start.sh`.

## Commands

```bash
python -m pytest -q                    # full suite (~9 min with the emulator + browser tests; offline)
ruff check .                           # lint (config in pyproject.toml); --fix for autofixes
python manage.py screenshot_ui         # UI screenshots + audit -> screenshots/report.md
python manage.py screenshot_ui --target web   # same for the web viewer (needs the emulator)
python manage.py web_dev               # web viewer on the local Supabase emulator + demo data
python manage.py run_watch --site X    # live crawl (hits real sites; avoid in dev)
python manage.py queue_candidates      # queue unevaluated roster/batch candidates as needs-review (offline, no crawl, capped)
python manage.py cycle                 # scheduled job: pull triage, site requests, crawl, push, roster sweep
python manage.py sync_roster --sweep --dry-run   # roster sites due for a check (reads the public list only)
python manage.py cloud_check           # diagnose the Supabase config
python manage.py geocode_listings      # coordinates from Georef (live, laptop only; cached, resumable)
python manage.py fx_backfill           # official/MEP/blue history into FxDaily (live, laptop only; idempotent)
python manage.py place_distances       # nearest subte/train/metrobús/park per located listing (offline)
python manage.py value_listings        # train + backtest the valuation model, store estimates (offline)
python manage.py market_index          # weekly market index per barrio from stored listings (offline)
python manage.py canary                # one catalog page per site, structure check between full runs (live, read-only)
python manage.py replay_snapshot SITE  # re-run a site's adapter on its stored raw pages (offline; --kind failed|good)
python manage.py record_contract SITE --name N   # golden contract from a site's snapshot (offline); check_contracts verifies all
python manage.py synth_eval            # unknown-site config synthesizer vs known adapters (offline)
scripts/check.sh                       # the merge gate: lint, tests, strict screenshots (--fast skips screenshots)
scripts\check.ps1                      # same on native Windows (one-time: scripts\setup-local-stack.ps1, docs/DEV_SETUP.md)
```

Never run `run_watch`, `sync_agencies`, `add_site`, `geocode_listings`, `fx_backfill` or `seed_demo --force`
against real sites or the real `db.sqlite3` just to test something. Use the
fixtures in `watcher/tests/fixtures/` and the throwaway demo DB
(`PW_DB_PATH=... python manage.py seed_demo`).

### Reading live sites: allowed, read-only

Agents may **read** any live website: agency sites, roster lists, docs, anything
on the web. Use it to investigate, to save fixtures, or to check how a site behaves.
Read-only means:

- Only `GET`/`HEAD` requests. Never submit forms, send `POST`/`PUT`/`DELETE`, log in,
  create accounts, or change anything on a site.
- Never bypass CAPTCHA, login walls, paywalls or anti-bot controls.
- The crawl's politeness rules still apply: check robots.txt, send the honest
  User-Agent (`WATCHER["USER_AGENT"]`), keep ≥5s between requests, and fetch only
  the handful of pages the task needs. No bulk crawling from a dev session.
- One owner-approved exception (Issue #93, 2026-10-04): a **read-only JSON search `POST`**,
  the very query a site's own page sends to its own backend, is allowed for sites whose
  spec declares `api.read_only: true` (the api mode of `GenericConfigAdapter`). It goes through
  `SiteClient.post_json`, which enforces robots.txt, the >=5s gap and the honest User-Agent,
  and only the crawler uses it. Everything else that sends data (forms, logins, writes) stays
  forbidden, and a dev session never POSTs to a new site on its own initiative: that needs the
  owner's OK first (one test POST per site, then the spec).
- Saved pages go to `watcher/tests/fixtures/`, with session tokens (CSRF values,
  cookies) redacted.
- Writes stay forbidden. Never touch the real `db.sqlite3`, the real Supabase project
  or the user's `.env`. That is why the commands above still never run against real
  data. A dry-run `add_site <url>` (no `--save`) with a throwaway `PW_DB_PATH` is fine.

## Layout

- `watcher/fetch/`: robots-aware, rate-limited httpx client (`Fetcher`, `SiteClient`); `politeness.py` adds per-host
  Crawl-delay and adaptive backoff; compliance register + `takedown_site`: `docs/CRAWL_ETIQUETTE.md` (Issue #251); `shape.py` fingerprints the catalog page
  for drift detection (`services/drift.py`, `docs/DRIFT.md`, Issue #250); `snapshots.py` keeps scrubbed raw pages of the last
  good/failed crawl per site (local, git-ignored) and `replay_snapshot` re-runs the adapter on them offline (`docs/SNAPSHOTS.md`, Issue #223).
  `contracts.py`: golden contracts, i.e. saved pages + the parse they must keep giving (`record_contract`, `check_contracts`,
  `watcher/tests/contracts/`; Issue #250).
- `watcher/platforms/`: one adapter per platform (`tokko`, `pixel`, `xintel`,
  `generic` config-driven), all yielding `ParsedListing`. Every one runs `attributes.extract_attributes` over the card
  (baths, garage, expensas, age, photo URL); raise `catalog.REVISION` when a page starts parsing into more (Issue #449).
- `watcher/identity/`: which listings publish the same unit (Fellegi-Sunter scoring,
  clustering into `Property`, learning from the owner's duplicate decisions; ADR 0001).
- `watcher/geo/`: canonical CABA barrios (`barrios`, with each barrio's comuna), the street-block
  gazetteer that infers a missing barrio from other listings (`gazetteer`, `infer_barrios [--eval]`),
  and coordinates from Georef, the public national address API (`geocode`: cached per address in
  `Geocode`, only unambiguous matches in the published barrio's comuna; `geocode_listings` on the
  laptop, a few per `cycle`; the coordinates are pushed to the cloud and `listings_near(lat, lon, meters)` answers by
  distance, no PostGIS; Issue #224). `places.py` + `data/places.json` (GCBA open data, CC-BY-2.5-AR, `data/SOURCES.md`):
  nearest subte/tren/metrobús/park per located listing (`place_distances`, daily step in `cycle`; Issue #236).
- `watcher/valuation/`: hedonic gradient-boosting price estimate with split-conformal intervals,
  temporal backtest and a quality gate (`value_listings`, offline only; model card in
  `docs/valuation/MODEL_CARD.md`; Issue #233).
- `watcher/services/lifecycle.py`: the append-only `ListingEvent` log (first seen, price cuts/raises, status, relists, m2/rooms/barrio
  changes) written by ingest; `lifecycle_facts` reads it; `rebuild_listing_events` backfills it from observations (Issue #244).
- `watcher/market/`: the private market index per barrio (`index.py`: weekly USD/m² median and
  quartiles, inventory, new, removed, price-cut share, Kaplan–Meier days on market; per Property,
  sale homes in CABA, per barrio, barrio × kind and barrio × room band (`rooms:N`), median cut size, medians only from `MIN_N` units; `market_index`, and daily in `cycle`;
  pushed to the cloud `market_index` table for the viewer's Mercado page; Issue #234). `agency.py`: how each
  agency usually behaves on price (share cut, median days to the first cut, median total move; from the event log, min 10
  listings), pushed to `agency_behavior` for the Negociación card (Issue #235).
- `watcher/platforms/sitemap.py`: enumeration mode for sites whose only complete list is `sitemap.xml` (interwin, Issue #72): each unit's
  own page is read, 80 per run, and remembered in `CatalogRecord`; only ingest writes records. A stored listing still in the
  sitemap but unread makes the run incomplete, so nothing is delisted.
- `watcher/platforms/canonical.py`: the one normalize step between adapters and quality checks (Issue #448): shared
  property-type vocabulary (the site's words stay in `property_type_published`), "USD 1" placeholders and zero m²/rooms
  become "not published". It never repairs a value the quality checks must see.
- `watcher/services/`: `crawl_lock` (cross-process one-crawl-at-a-time lock file; every
  crawling command holds it), `ingest` (crawl → Listing/Observation), `changes`
  (price change, delisting), `matching`, `dedup`, `alerts`, `push_alerts` (Telegram/ntfy, Issue #239), `health_alerts`,
  `manual_run`/`manual_sync` (in-app buttons), `roster_triage`, `roster_sweep` (last step of a scheduled `cycle`: new roster
  sites and stale machine verdicts, a few per run; never a person's decision or a site that refused us; Issue #423).
- `watcher/management/commands/`: CLI entry points (`run_watch` is the
  Task Scheduler target).
- `watcher/views.py` + `templates/watcher/`: server-rendered control panel;
  all CSS lives in `base.html` as tokens (no JS framework, no static build).
- `watcher/devtools/`: demo data + screenshot/audit tooling (dev only).
- `watcher/onboarding/synth.py`: builds a GenericConfigAdapter spec for an unknown site
  (finds cards/fields, validates by parsing); `eval.py`/`synth_eval` score it against
  the real adapters on fixtures (`test_synth.py` requires 100% recall + prices). When
  improving it, add the failing page as a fixture + CASES entry first. When links and
  pagination find no catalog, `sitemap_catalog_urls` reads sitemap.xml (robots `Sitemap:` lines,
  one index level, <=4 fetches, <=500 URLs, sale-looking same-host pages) via the SiteClient. When the chosen cards
  lack the type (or m²), `detail_fetch_for` samples <=3 same-host detail pages and adds a `detail_fetch` from
  generic extractors ("Tipo de unidad:" label, the `<h1>`, "Superficie cubierta:"; Issue #395).
- `watcher/cloud/` + `supabase/migrations/`: push results to / pull web triage from the
  Supabase copy the web viewer reads (`docs/CLOUD.md`). `watcher/devtools/cloudstack.py`
  is a local Supabase emulator (Postgres + PostgREST + fake auth) for tests and dev.

## Rules that must not regress

- **Politeness guardrails**: robots.txt every run, ≥5s between requests *across
  all sites* (one shared `Fetcher` per run), honest User-Agent. Don't add
  concurrency to crawling (enforced across processes by `services/crawl_lock.py`).
- **Minimal data**: no descriptions, photos or agent contact data are stored. Two owner-approved
  refinements (2026-10-06, epic #242): the **URL** of a listing's main photo may be stored (the
  viewer loads it from the source; the image is never downloaded or stored), and structured
  attributes may be **extracted** from a description at scrape time (expensas, age, garage...)
  as long as the description text itself is never stored.
- **Human-in-the-loop**: parse anomalies are flagged for review, never auto-resolved.
  Duplicates (Issue #232, `docs/adr/0001-property-identity.md`): a probabilistic model links
  only near-certain pairs (>= 0.98, same-basis m² within 3%, no rooms conflict) and queues the
  rest for review; every automatic link is shown and reversible, and the owner's confirm/reject
  decisions are constraints the model never overrides. Onboarding is the exception by design (Issue #108): a new site is enabled
  without a human when it passes the objective quality gates (`services/site_quality`:
  complete enumeration, plausible prices, links on its own host, a location on most
  listings), then stays on probation (`SiteHealth.probation_runs_left`): its first runs are
  re-checked before anything is written, a failure pauses it, and alerts for its matches are
  held until probation ends. A repair proposal for a paused or stale site is applied the same way
  when it passes the gates and finds >= 80% of the stored listings (`config_repair`). Don't weaken a
  gate to make a site pass; fix the spec.
- **Native price is never overwritten**; each scrape appends an `Observation`.
- **Delisting only after N misses on a complete enumeration**; a partial crawl
  must never delist.
- An LLM is never called during scheduled crawls (onboarding only, optional).

- **Cloud**: the service_role key stays on the laptop; the web viewer only gets the anon
  key. Every cloud table has RLS gated on `public.viewers`. Schema changes = a new
  `supabase/migrations/<timestamp>_*.sql` file (never edit an applied one) plus tests in
  `test_cloud.py` against the emulator.

## Current direction (owner decisions, 2026-10-06)

- Quality first: epics #218 (engineering foundation) and #242 (decision-intelligence layer:
  geocoding, property identity, valuation, market index, negotiation, location, cost, ranking,
  push alerts). Pick work from them before anything else.
- **Frozen** (label `frozen`): new multi-user / SSO / cloud expansion (#122, #153, #155, #166,
  #167) until the data foundation and coverage phases are done. Fixing what already shipped is fine.
- The **web viewer is the one product UI**; the Django panel becomes operations-only (sites,
  runs, review queues, admin). Don't add product features to the Django panel.

## Working autonomously (the user reviews after the fact)

The user wants progress without waiting on them; they review merged work and
steer by interrupting. Work is driven from the GitHub backlog. **Follow
[`docs/GITHUB_WORK_MANAGEMENT_PROTOCOL.md`](docs/GITHUB_WORK_MANAGEMENT_PROTOCOL.md)**
for task selection (priority label first; within a priority level, bugs before
enhancements and docs, then unblocking, then oldest), claiming, the plan posted
on the Issue, validation, merging and the final-report template. `AGENTS.md` only points here and there.

Rules that hold in every case:

- One Issue-numbered branch per task, from the latest `origin/integration` (PRs target
  `integration`; only the promotion PR targets `main`, see the protocol §12):
  `<work-type>/<issue-number>-<short-kebab>` (`fix`, `feat`, `docs`, `refactor`,
  `test`, `chore`). This replaces the old `claude/...` naming. Never work on `main`.
- Build the change with tests; for UI, run the `ui-review` skill (both targets
  when `web/` is touched).
- The full `scripts/check.sh` must pass locally (the emulator and Chromium are set
  up by the session hook: `PW_CHROMIUM_EXECUTABLE`, `.tools/postgrest`).
- Open a PR (clear summary + test plan, with the `scripts/check.sh` result pasted in the
  template's "Local verification" section). When nothing is waiting on a review thread,
  **merge it yourself** (merge commit). **GitHub Actions is retired** (owner decision,
  2026-10-08; the workflows are disabled, the files kept): the merge gate is a full local
  `scripts/check.sh` run on the PR head merged with its base. Never merge without it;
  #194 shipped a viewer that didn't parse because this was skipped.
- Keep PRs focused (one feature/fix each). Never touch the real Supabase project,
  the user's `.env` or the real `db.sqlite3` from a dev session, and never write
  to a live site; use the emulator and fixtures. Reading live sites is allowed
  (see "Reading live sites" above).

**Cloud vs. Windows:** in a Claude Code cloud container the fresh clone *is* the
canonical repository (don't look for a Windows path or conda env). The
native-Windows rules (canonical path, no extra worktrees or clones) apply only on
the user's machines.

Things only the user can do (accounts, secrets, deploy settings) go in
`docs/SETUP_CLOUD.md` as short checklists; don't block on them.

## Conventions

- **Version** (Issue #180): `VERSION` (semver) is the app version; the commit comes from git (or `BUILD_INFO` / `PW_BUILD_COMMIT`). Bump `VERSION` in the **promotion PR** (integration -> main): patch for fixes, minor for features, major for a breaking schema or data change. `manage.py app_version`, the local sidebar, the viewer footer (and `/version.json` on Vercel) show it.

- Tests assert on rendered markup (`b"<table class=\"stack\">"`, header text,
  CSS rules), so template/CSS changes usually need test updates. Run the suite.
- Comments often cite "Prompt #N" / kickstart sections: design history from
  earlier sessions. Keep them accurate when changing the code they describe.
- UI changes: follow `docs/WEB_APP_DESIGN_STANDARDS.md` and run the
  `ui-review` skill (`.claude/skills/ui-review/SKILL.md`) before committing;
  `screenshot_ui --strict` runs in `scripts/check.sh`.
- Demo data (`watcher/devtools/demo_data.py`) should show every UI state; extend
  it when adding one.
- Viewer architecture (Issue #226): `web/app.js` dispatches routes; `runtime.js` owns
  navigation sequences, `shell.js` owns login/badges, `views/` owns each page, and
  listing/navigation state modules hold reusable rules. Optional views and Leaflet
  load on demand. `npm ci` installs development checks; `npm run check` runs lint,
  format, checkJs, unit tests and asset budgets without a production build.
- Viewer structure (Issue #426, owner: "too many sections"): three tabs (Matches, Explore = list/map/market, Searches), the rest in
  the menu. New detail goes in a `fold` (`ui.js`) whose title row already gives the answer, rare filters in `filterPanel`, wide tables
  use `table.compact`. Never fold a warning. Don't add a tab or an always-open card. The `*_open` screenshot pages audit what is folded.
- Viewer logic (Issue #226): pure functions in `web/*.js` have Node unit tests in `watcher/tests/js/`
  (`npm test`; pytest runs them through `test_web_logic.py`). A rule that exists
  in both JS and Python (page window, axis ticks, agency URL form, negotiation facts) gets a parity test there.
- Logs (Issue #225): `watcher/logs.py` writes JSON lines to `logs/watcher.jsonl` with `run_id` and `site` on each record;
  emit with `logs.event(name, **fields)`, tag a block with `logs.bind(site=...)`. Counts and names only, never listing text.
- `node --check web/*.js` is not a real syntax check for the viewer (it passes an ES module with a syntax error on
  current Node); `test_web_syntax.py` parses each file as a module. Run health + stale-sync banner: `docs/OBSERVABILITY.md` (Issue #225).
- Map page (Issue #227): Leaflet 1.9.4 is vendored in `web/vendor/leaflet/` (unmodified; `test_vendored_web.py` checks its
  hashes); the tiles come from OpenStreetMap, the only third-party origin the CSP allows (`img-src`). Tests and screenshots
  answer tile requests with a blank PNG (`screenshots.serve_blank_tile`): nothing in the gate touches the network.
- New migrations: `python manage.py makemigrations watcher` and commit them.
- Dependencies: edit `requirements*.txt`, then re-lock with the `uv pip compile` commands in
  the README (keep the `.lock` files in sync). Install from the `.lock` files.
