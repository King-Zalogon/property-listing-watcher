# CLAUDE.md

Local, single-user Django app that crawls Argentine real-estate agency sites
and surfaces listings matching the user's criteria. The user runs it on native
Windows in a conda env (`property-watcher`); cloud sessions install deps via
`.claude/hooks/session-start.sh`.

## Commands

```bash
python -m pytest -q                    # full suite (~20s, offline fixtures)
ruff check .                           # lint (config in pyproject.toml); --fix for autofixes
python manage.py screenshot_ui         # UI screenshots + audit -> screenshots/report.md
python manage.py run_watch --site X    # live crawl (hits real sites; avoid in dev)
```

Never run `run_watch`, `sync_agencies`, `add_site` or `seed_demo --force`
against real sites or the real `db.sqlite3` just to test something. Use the
fixtures in `watcher/tests/fixtures/` and the throwaway demo DB
(`PW_DB_PATH=... python manage.py seed_demo`).

## Layout

- `watcher/fetch/`: robots-aware, rate-limited httpx client (`Fetcher`, `SiteClient`).
- `watcher/platforms/`: one adapter per platform (`tokko`, `pixel`, `xintel`,
  `generic` config-driven), all yielding `ParsedListing`.
- `watcher/services/`: `ingest` (crawl → Listing/Observation), `changes`
  (price change, delisting), `matching`, `dedup`, `alerts`, `health_alerts`,
  `manual_run`/`manual_sync` (in-app buttons), `roster_triage`.
- `watcher/management/commands/`: CLI entry points (`run_watch` is the
  Task Scheduler target).
- `watcher/views.py` + `templates/watcher/`: server-rendered control panel;
  all CSS lives in `base.html` as tokens (no JS framework, no static build).
- `watcher/devtools/`: demo data + screenshot/audit tooling (dev only).

## Rules that must not regress

- **Politeness guardrails**: robots.txt every run, ≥5s between requests *across
  all sites* (one shared `Fetcher` per run), honest User-Agent. Don't add
  concurrency to crawling.
- **Minimal data**: no descriptions, photos or agent contact data are stored.
- **Human-in-the-loop**: duplicates, roster candidates and parse anomalies are
  flagged for review, never auto-resolved.
- **Native price is never overwritten**; each scrape appends an `Observation`.
- **Delisting only after N misses on a complete enumeration**; a partial crawl
  must never delist.
- An LLM is never called during scheduled crawls (onboarding only, optional).

## Conventions

- Tests assert on rendered markup (`b"<table class=\"stack\">"`, header text,
  CSS rules), so template/CSS changes usually need test updates. Run the suite.
- Comments often cite "Prompt #N" / kickstart sections: design history from
  earlier sessions. Keep them accurate when changing the code they describe.
- UI changes: follow `docs/WEB_APP_DESIGN_STANDARDS.md` and run the
  `ui-review` skill (`.claude/skills/ui-review/SKILL.md`) before committing;
  `screenshot_ui --strict` runs in CI.
- Demo data (`watcher/devtools/demo_data.py`) should show every UI state; extend
  it when adding one.
- New migrations: `python manage.py makemigrations watcher` and commit them.
- Dependencies: edit `requirements*.txt`, then re-lock with the `uv pip compile` commands in
  the README (CI checks the `.lock` files are in sync). Install from the `.lock` files.
