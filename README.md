# Property Listing Watcher

A locally-run, single-user tool that watches curated Argentine real-estate
**agency** websites and surfaces listings matching your search criteria — so you
stop manually re-checking sites that don't publish on the mass portals.

**Milestone 1** tracks Hakim Propiedades (Tokko) end to end. **Milestone 2** adds
Mandia Propiedades (Pixel) and cross-site duplicate detection. **Milestone 3**
adds custom-site support via a config-driven generic adapter, proven on Elite
Propiedades (WordPress + RealHomes). See `property-watcher-kickstart.md` for the
full design, guardrails, and roadmap. UI/UX/accessibility/performance work
follows `docs/WEB_APP_DESIGN_STANDARDS.md`. Working across more than one
machine (desktop + laptop)? See `docs/MULTI_DEVICE_WORKFLOW.md` and
`MANUAL.md`'s ["Setting up a new machine"](MANUAL.md#10-setting-up-a-new-machine)
section — this project runs on native Windows on each machine, not WSL2.

## Web viewer (optional)

Browse matches from anywhere: the laptop pushes a private copy of the results
to Supabase and a static viewer on Vercel reads it (sign-in required; you can
mark seen / dismiss / add notes and request new sites from the web, and the
laptop syncs them back). One-time setup: [docs/SETUP_CLOUD.md](docs/SETUP_CLOUD.md);
architecture: [docs/CLOUD.md](docs/CLOUD.md).

## Guardrails (always on)

- **robots.txt respected** every run. (Hakim has none → nothing disallowed.)
- **Polite rate limit**: ~1 request / 5s per site, honest contactable
  User-Agent. Configure in `config/settings.py → WATCHER`.
- **Minimal data only**: source, publication id, URL, type, neighborhood,
  address block, price+currency, m², rooms, timestamps, and normalized property
  attributes. Description text is parsed in memory and never stored; the main
  photo URL may be stored, but the image is never downloaded. No owner/agent
  contact data is collected. Nothing is republished: the optional web viewer is
  a private, sign-in-only copy for the owner.
- **Human-in-the-loop**: duplicates and parse anomalies are flagged for review,
  never auto-resolved.
- **Mandia consent**: confirm the owner is fine with periodic gentle access
  before enabling scheduled runs against Mandia.

## Setup

The project runs in **its own Python environment**, a `.venv` folder inside the project. Its
packages (numpy, pandas, scikit-learn...) are pinned in `requirements.lock` and can't clash with
other Python projects on the same machine, nor break them.

**Easiest:** double-click `setup.bat` once. It creates `.venv` with Python 3.11, installs the
pinned dependencies, runs the migrations and asks for your admin login. Every `.bat` file
(`start_watcher.bat`, `scheduled_run.bat`, `scheduled_poll.bat`) then finds `.venv` by itself.

**By hand**, in PowerShell from the project folder (needs Python 3.11 from python.org):

```powershell
py -3.11 -m venv .venv                     # once: creates .venv\ (git-ignored)
.\.venv\Scripts\Activate.ps1               # every new terminal; the prompt shows (.venv)
python -m pip install --upgrade pip
pip install -r requirements.lock           # exact pinned versions (see "Dependencies")
python manage.py migrate
python manage.py seed_data                 # Hakim + Mandia + v1 criteria (first time only)
python manage.py createsuperuser           # for the admin UI (first time only)
```

All commands below assume the environment is active (`(.venv)` in the prompt). Without
activating, call it directly: `.\.venv\Scripts\python.exe manage.py ...`.

If PowerShell refuses to run `Activate.ps1` ("running scripts is disabled"), allow local scripts
once for your user: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

**Moving from the global Python** (the project used to be installed into the machine-wide
Python 3.11): create `.venv` as above, then check with `.\.venv\Scripts\python.exe manage.py
check`. Your data (`db.sqlite3`) and `.env` stay where they are. If installing this project's
requirements into the global Python broke other tools there (e.g. streamlit or prince needing
`pandas<3` and `numpy<2`), restore their versions in the global Python, outside `.venv`:

```powershell
deactivate                                  # if (.venv) is active
python -m pip install "numpy<2" "pandas<3"
```

**Conda** still works: a `property-watcher` conda env is used when there is no `.venv`
(`conda create -n property-watcher python=3.11 -y`, `conda activate property-watcher`, then the
same `pip install` / `manage.py` lines). `.venv` wins when both exist.

(See `MANUAL.md` for a full task-by-task guide.)

## Use

```powershell
# Crawl, record observations, detect price changes / delistings, flag dups:
python manage.py run_watch
#   --site Hakim        limit to one site (name substring)
#   --no-fx             skip the ARS->USD rate fetch
#   --force-paused      also run sites paused by a parse anomaly

# Onboard a new (custom) site — detect platform, dry-run a proposed config:
python manage.py add_site https://example.com.ar/
#   prints platform + enumeration count + a parsed sample (zero DB writes)
#   --save   persist Site + SiteConfig DISABLED; enable in admin after review

# Onboard a whole batch of reconnaissance-cleared candidates at once:
python manage.py add_sites_batch --config batch_candidates.yaml
#   per-candidate status: added / dry-run-ok / needs-review / rejected / skipped
#   --auto-approve   persist AND ENABLE the candidates that pass the objective
#                    quality gates (complete enumeration, plausible prices, links
#                    on the site's own host, a location on most listings); the
#                    rest are reported with the reasons and nothing is saved.
#                    Config-driven sites start on probation (3 runs re-checked,
#                    alerts held). Never overrides a robots.txt disallow.
python manage.py activate_sites    # same gates for sites saved disabled and never run
#   --dry-run        crawl and report, enable nothing

# Validate filtering on live data WITHOUT touching stored criteria (read-only):
python manage.py validate_matches --neighborhood "Villa Urquiza" --no-max-price
#   prints each match (fields + source link) and a tally of what each rule excluded
#   flags: --price-min/--price-max/--no-min-price/--no-max-price, --m2-min/--m2-max,
#          --neighborhood (repeatable), --operation, --currency

# Local UI:
python manage.py runserver
#   http://127.0.0.1:8000/        -> "new matches" page
#   http://127.0.0.1:8000/admin/  -> review listings, criteria, dups, site health
```

### Alerting

`run_watch` sends a private notification for new matches, price drops, and
reserved→active reopens — once per event. Configure the backend in `.env`
(copy `.env.example`):

- **Toast** (`PW_NOTIFIER=toast`, default): a local Windows desktop toast (needs
  `winotify`). Best when you're at the machine.
- **Self-email** (`PW_NOTIFIER=email`): a summary to your own inbox via Gmail
  SMTP using a **Gmail App Password** in `.env` (never committed).
  **Recommended for Task Scheduler runs**, since toasts need an active session.
- **Instant push** (`PW_PUSH=telegram` / `ntfy`, opt-in, on top of the above): one rich
  message per new matching unit, with the photo link, price, valuation range and links.
  Setup: [`docs/PUSH_ALERTS.md`](docs/PUSH_ALERTS.md).

Use `run_watch --no-alerts` to skip sending.

### Crawl time limits and slow sites

Each HTTP request has a 30-second timeout (`REQUEST_TIMEOUT_SECONDS`) and up to
three attempts (`MAX_RETRIES`), with the configured polite delay between requests.
Separately, each site has a 15-minute wall-clock budget
(`SITE_CRAWL_BUDGET_SECONDS`). It is checked at request boundaries: a request
already in flight is allowed to finish, while no next request starts after the
site budget expires. The 15-minute default allows three times the 250-second
minimum-delay baseline for a 50-page catalog, leaving room for retries, robots,
and detail requests. This budget resets for every site; there is no separate
global run deadline, so a multi-site run may take longer than 90 seconds overall.
The run history labels a site `Timed out`,
records pages, request attempts, retries, elapsed time, and a query-free progress
marker. Timed-out sites are incomplete; their existing listings are preserved
and absence-based delisting is skipped. Page caps and robots rules still apply.

### Operational health (making silence trustworthy)

Because *silence means "nothing matched"*, failures must be loud. `run_watch`
also sends **operational alerts** (distinct subject `⚠ Property Watcher health`):
a site's crawl crashing, a site **transitioning into paused** (breakage), a site
**stale** (no successful run in `PW_STALE_HOURS`, default 24), or the **FX rate
unavailable**. These fire on the *transition into* the failure and **once on
recovery** — never every run while broken.

```powershell
python manage.py status     # per-site liveness + counts + match count
python manage.py heartbeat --force   # positive "still alive" digest
python manage.py prune_observations  # bounded retention (keep>=N, window)
```

Enable a periodic positive **heartbeat** with `PW_HEARTBEAT=1` and schedule
`heartbeat` (e.g. weekly). Its purpose is affirmative proof of life.

> **Inherent limit (read this):** if neither the laptop schedule nor the
> configured GitHub Actions schedule runs, **nothing runs and nothing can
> self-alert**. The heartbeat's *absence* is then your signal, so note its
> cadence and treat missing heartbeats as "investigate". Check both Task
> Scheduler history and the **Hosted property cycle** workflow in GitHub Actions.

> **Honest expectation:** with the stored 45–80k / Villa Urquiza criteria, the
> cheapest Villa Urquiza sale stock across the three agencies is ~USD 83k, so
> **alerts will be silent until coverage grows or the band is revisited**. That
> silence is a real signal, not a malfunction. The two levers are both your call:
> add agencies via `add_site` (more coverage), or deliberately revise the band (a
> market decision — not loosening to manufacture results). Use `validate_matches`
> to see the real stock and decide.

### Validating the filter

The stored v1 criteria (Villa Urquiza / sale / ≥35 m² / USD 45–80k) can legitimately
yield zero matches when stock sits above the band. To confirm the *filtering* is
correct on real data, use `validate_matches` with ad-hoc overrides — e.g.
`--neighborhood "Villa Urquiza" --no-max-price` surfaces the full Villa Urquiza
sale stock across all sites with source links and an exclusion tally. Open a few
links, confirm parsed fields and inclusion/exclusion look right; the stored
`SearchCriteria` are never modified by this command.

## How it works

- **Fetcher** (`watcher/fetch/`): robots-aware, rate-limited httpx client with
  retry/backoff.
- **Adapters** (one interface, many platforms — `watcher/platforms/`): each
  parses category result **cards** (most minimal fields are on the card; see
  *Detail enrichment* for the exception), mapping to a shared `ParsedListing`.
  - `tokko.py`: enumeration walks `/{category}?p=N` until the
    `--NoMoreProperties--` sentinel. One adapter covers every Tokko agency site.
  - `pixel.py`: HTML-only (Pixel has no public API). Enumeration walks
    `/listing?user_id={id}&purpose=sale&page=N` until no `rel="next"` link. The
    stable id is the displayed **Código** (not the `/ad/` slug). Sold/reserved
    badges delist immediately; the publishing agency is captured as
    `source_agency` (Pixel runs a shared-listings network), defaulting to the
    site owner.
  - `generic.py` (`GenericConfigAdapter`): reads a per-site **`SiteConfig.spec`**
    (enumeration strategy + per-field extraction rules with transforms) and
    yields the same `ParsedListing` deterministically. One generic mechanism
    covers any non-platform site; RealHomes (WordPress) ships as a preset
    (`platforms/presets.py`). Runtime parsing is always selectors/structured
    data — never an LLM.
- **Detail enrichment** (opt-in per site via `SiteConfig.spec.detail_fetch`):
  principle is **no _unnecessary_ detail fetches** — fetch a listing's detail
  page only where its card lacks a needed *minimal* field, and only on a complete
  enumeration. Elite/RealHomes cards omit the street address, so it's recovered
  from the detail page's `<address>` (populating `address_block` +
  `address_block_key`, which lets Elite join cross-site dedup). Tokko/Pixel cards
  are complete, so they never detail-fetch.
- **Onboarding ladder** (`add_site` / `add_sites_batch` + `watcher/onboarding/`):
  to support a new site, climb the cheapest robust rung that yields the minimal
  fields, stopping early: (1) structured data (REST/JSON-LD/sitemap),
  (2) platform preset — RealHomes, Houzez, and Mapaprop are all reusable across
  multiple agencies (`watcher/platforms/presets.py`); one-off custom sites get
  a hand-authored per-host spec instead (`watcher/platforms/site_specs.py`),
  (3) wrapper induction from one example (`onboarding/induction.py`, no LLM),
  (3b) automatic config synthesis with no example (`onboarding/synth.py`): finds
  the listing cards and fields on the catalog page and validates the spec by
  parsing it (used automatically for unknown sites; the result waits for your
  approval; measure it with `python manage.py synth_eval`),
  (4) a *local* LLM via Ollama as a one-time config author
  (`onboarding/llm.py`). Each rung outputs a stored `SiteConfig`; a human-reviewed
  dry-run gates enabling. **The app runs with no Ollama installed**, and an LLM
  is never called during scheduled crawls.
- **Surface kind** (`Observation.surface_kind`): the card exposes one surface
  (total built / covered / land); the kind is stored and shown ("47 m² total")
  so the basis is explicit and comparable.
- **Structured listing facts** (`Observation`): expensas, age, garage, balcony,
  terrace, floor, disposition, orientation, mortgage eligibility, amenities,
  bathrooms, and a URL for the main photo when the existing catalog payload
  provides them. Each parsed field records its source. `run_watch` prints field
  coverage per site; missing or ambiguous values stay unknown.
- **Cross-site dedup** (`watcher/services/dedup.py`): candidates match on
  address block + comparable m² (same surface kind) + type + rooms — never
  price; each creates a *pending* `DuplicateFlag` for human review in admin.
- **Change tracking** (`watcher/models.py`): each scrape appends an
  `Observation`; the native price is never overwritten. Price changes diff the
  newest two observations on the **native amount**. ARS listings are converted
  to USD via the **blue rate** (not official) and flagged approximate; the filter
  applies to the converted value.
- **Delisting** (`watcher/services/changes.py`): a listing is delisted only
  after N consecutive misses (default 3) **and only on a fully successful
  enumeration** — a partial crawl never causes false delistings.
- **Breakage detection** (kickstart §6): if a page returns HTTP 200 with a
  substantial body but no parseable cards, the site is **paused** and flagged;
  no garbage is written and no false delistings fire.
- **Status: active / reserved / delisted.** Only Pixel exposes a badge
  (`Vendido` → delisted, `Reservado` → reserved); Tokko/RealHomes cards carry no
  badge, so those listings change status only via the N-miss absence rule. A
  cleared badge returns a listing to active. **Reserved listings still appear in
  matches, labeled `RESERVED`** — a reservation can fall through.
- **Private alerting** (`watcher/notify/`, `services/alerts.py`): after each
  `run_watch`, fire a private notification for actionable, criteria-matching
  changes — new matches, price drops, and reserved→active reopens (plus pending
  duplicates) — **once per event** (idempotency via the `Notification` table).
  Backends: desktop **toast** (default, local) or **self-email** (opt-in). Alerts
  are self-notification only; they keep attribution + source links and are never
  republished. Alert dedup is **per-event** (a second price drop or a re-entry
  into the band re-alerts; the same event never repeats).
- **Operational health** (`services/health_alerts.py`): separate, clearly-marked
  alerts for run crashes, paused sites, staleness, and FX outages (transition-in
  + once-on-recovery) so *silence stays trustworthy*; plus `status`/`heartbeat`
  for proof of life and `prune_observations` for bounded history.

## Scheduling on Windows (Task Scheduler)

`scheduled_run.bat` runs `cycle`: pull web triage, crawl, push to Supabase. The laptop's
`db.sqlite3` is the database, so anything you do by hand between runs (duplicate decisions,
`geocode_listings`, `value_listings`) stays. It used to run `cycle --shared-state`, which restored
a cloud checkpoint over `db.sqlite3` at every run and wiped that work; with GitHub Actions retired
the laptop is the only runner, so `--shared-state` is now refused unless `PW_SHARED_STATE=1`.
A run that finds the previous one still crawling waits up to 15 minutes, then skips (logged in
`run_watch.log`): pick an interval longer than a full crawl. For unattended local alerts, set
`PW_NOTIFIER=email` in `.env` — desktop toasts need an active session, self-email
does not.

1. Use the provided `scheduled_run.bat` in the project root (it finds the project's
   `.venv`, or the conda env, and runs the cycle), or create your own:
   ```bat
   @echo off
   cd /d "%~dp0"
   .venv\Scripts\python.exe manage.py cycle --trigger scheduled >> run_watch.log 2>&1
   ```
2. Open **Task Scheduler → Create Task**.
   - *General*: "Property Watcher"; run whether logged on or not.
   - *Triggers*: New → Daily. Keep this as the only routine schedule if you
     do not want an additional hosted run each day.
   - *Actions*: New → Start a program → Program: the full path to
     `scheduled_run.bat`. Start in: the project directory.
   - *Conditions*: start only if a network connection is available.
3. Test with **Run** in Task Scheduler, then check `run_watch.log`.

## Dependencies

`requirements.txt` / `requirements-dev.txt` list what the project needs (ranges);
`requirements.lock` / `requirements-dev.lock` pin the exact versions every machine
and CI install (generated with [uv](https://docs.astral.sh/uv/), `--universal` so
one lock covers Windows and Linux). After editing a `requirements*.txt`, re-lock:

```powershell
pip install uv
uv pip compile requirements.txt --universal --python-version 3.11 -o requirements.lock
uv pip compile requirements-dev.txt --universal --python-version 3.11 -o requirements-dev.lock
# to upgrade everything, add --upgrade
```

CI fails if a lock no longer matches its `.txt`.

## Tests

```powershell
.\.venv\Scripts\Activate.ps1
pytest -q
# Reproduce a shuffled full-suite run (use a different seed to probe isolation).
pytest -q --random-order --random-order-bucket=global --random-order-seed=22101
ruff check .        # lint (pip install -r requirements-dev.txt)
```

Parser tests run fully offline against saved raw-HTTP fixtures in
`watcher/tests/fixtures/` (captured with the same httpx client the scraper uses).
With GitHub Actions retired, run the full `scripts/check.sh` locally before
merging; it shuffles the suite globally with a recorded seed
(`PW_TEST_ORDER_SEED`, default `22101`).

Browser tests own a disposable emulator database and fixture-managed browser contexts.
Playwright fixes Date to a database timestamp; timer-boundary tests advance virtual
time explicitly. Keep mutations test-local: do not restore shared rows in test
finally blocks, sleep to cross a time boundary, or retry failed assertions.
Record random-order seeds with failures so they can be reproduced.

## UI screenshots & design review

`screenshot_ui` captures every page with headless Chromium, using deterministic
demo data in a **throwaway database** (your `db.sqlite3` is never touched), and
audits each capture for horizontal overflow, WCAG AA text contrast, unlabeled
controls, small mobile tap targets and console/HTTP errors.

```powershell
pip install -r requirements-dev.txt
python -m playwright install chromium          # once

python manage.py screenshot_ui                 # desktop + mobile, dark + light
python manage.py screenshot_ui --scenarios demo empty --viewports desktop tablet mobile
python manage.py screenshot_ui --pages matches sites --viewports mobile --strict
```

Output: `screenshots/<scenario>/<page>--<viewport>--<theme>.png` and
`screenshots/report.md` (git-ignored). `--compare <earlier-output-dir>`
pixel-diffs against a previous capture and lists what changed, with
highlighted diff images, so a CSS tweak's side effects are easy to spot. `--strict` exits non-zero on any finding;
CI runs it that way and uploads the images as the `ui-screenshots` artifact.

The few small WebP captures in `docs/screenshots/` are regenerated with
`python scripts/docs-screenshots.py` (demo data only).
Claude Code picks up the review loop from `.claude/skills/ui-review/SKILL.md`.

## Deferred (later milestones)

JS-rendered / anti-bot sites (Playwright); **live end-to-end validation of the
generic rungs 3–4** (wrapper induction + local-LLM — built + mocked-tested, but
need a genuinely bespoke target; Elite is handled at rungs 1–2); covered-precise
m² filtering (detail-fetch recovers missing *minimal* fields only); and a "needs
manual price/data check" bucket for `$1`/missing prices and the `m²=0.00`
source-quirk listings.

**Feature-complete for its scope.** The remaining value is in *operating* the
tool — deploy it on Task Scheduler, add Villa Urquiza agencies via `add_site`,
and decide on the ~USD 83k-floor band — not in new features. Reopen the build
only for a concrete need: a real bespoke site to onboard (which would finally
validate ladder rungs 3–4), a site that requires JS rendering, or a confirmed bug.
