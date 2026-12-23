# Observability (Issue #225)

What lets the owner see a problem before a friend does.

## Per-site run metrics

Every site run already records pages, requests, retries, duration, listings read, new, price changes, delisted and the
quality metrics (valid listings, price/area/location/type coverage, HTTP errors) in `SiteRun`. Each push copies the
latest 1,500 of them to the cloud table `site_run_metrics` (counts and coverage only, no listing data). **Admins
only** can read it (RLS `is_admin()`); the admin Sites page has a **Run health** column per site: the latest verdict
(good / doubtful / failed) and a sparkline of the listings read over the last runs with the last price coverage.
A site that is degrading shows up there (and in the DEGRADED / STRUCTURE CHANGED alerts) before anyone notices.

Apply `supabase/migrations/20261018000000_site_run_metrics.sql` in the SQL Editor (or let promotion to `main` do it);
until then the push says so in its warnings and everything else still syncs.

## Structured JSON logs

Every command writes one JSON object per line to `logs/watcher.jsonl` (rotating, 5 MB x 5, git-ignored; `PW_LOG_JSON=0`
turns it off, `PW_LOG_DIR` moves it; never written by the test suite). Each line has `ts` (UTC), `level`, `logger`,
`event` and, when known, `run_id` and `site`, plus the event's fields: `run_start` / `run_finish`, one `site_run` per
site (outcome, verdict, pages, requests, retries, duration, listings read, new, price changes, delisted, coverage),
one `cycle_step` per cycle step (ok or not, seconds, result or error), the crawler's
`site_crawl_progress` lines, and one `roster_check` per agency the roster sweep looked at (why, result, reason).
Only counts and names are logged. To follow one site: `findstr /c:"\"site\": \"Hakim" logs\watcher.jsonl`.

## Stale-sync banner

`last_push_at` (written by every push) is read by every page that shows data. If it is older than 30 hours, the page
shows "The laptop has not synced for N hours: the data may be out of date." to everybody, so a friend knows not to
trust a missing listing and the owner sees it without opening a log. It needs no secret and does not depend on the
cycle running.

## The dead-man's switch (an owner decision)

A banner only helps whoever opens the viewer. To be *told* when the laptop is off, something outside the laptop has to
look: GitHub Actions is retired, so the options are a free uptime-style service that GETs a small public endpoint, or a
Supabase `pg_cron` job. Neither needs the service_role key, but both need an account and a notification channel (ntfy or
Telegram, already used by `push_alerts`). Not built: say if you want it and which service.

## JS syntax in the gate

`node --check web/app.js` is **not** a reliable check for the viewer: on current Node it accepts a `.js` ES module that
has a syntax error. `test_web_syntax.py` parses every `web/*.js` as a module through stdin (`--input-type=module`), which
does fail, and is part of the suite.

## Offline coverage ranking (#410)

Run `python manage.py crawl_report` locally or export with
`python manage.py crawl_report --redact > coverage.json`. The latter assigns temporary
host labels. Neither includes raw messages, URLs, listing data or site names.
Site runs use the current host, with deleted sites grouped under unknown. Hosts sort by
non-OK attempts then estimated missing field values. Paused skips are separate.
Last success uses the parent run start. Causes are evidence-based hints, not diagnoses.
Elapsed percentiles use nearest ranks over positive samples. HTTP errors include only
measured runs. Field estimates use rounded parsed coverage (legacy fallback to unique
valid rows). Each field reports rows and runs measured, so zero rows means unknown.

## Detail refresh (#412)

Apply local migration 0045 with `python manage.py migrate`. After complete discovery
and resume validation, generic adapters fill missing fields only. New detail targets
precede retries. DetailRefresh stores normalized facts locally for 30 days and
tracks missing targets, the last successful extraction and a fingerprint of the
URL, extractor rules and version. Legacy markers without this fingerprint are due
for validation. Empty and failed responses retry after 6 hours, doubling up to
7 days. Changed extractors or URLs invalidate reuse. The historical observations
are preserved.

The detail phase uses at most 60 wire attempts or the lower configured limit
and 300 seconds within the site window. Repair discovery and proposal validation
share another ceiling of 24 attempts and 180 seconds within the remaining time.
Nested limits include retries and redirects. No wait starts past the optional
deadline. As for catalogs, an in-flight request may finish after the deadline.

## Incremental catalogs (#413)

Apply Django migration 0046 locally (`python manage.py migrate`). Eligible public
catalog GETs through SiteClient revalidate ETag or Last-Modified. The cache stores
normalized rows, pagination metadata and a validator for up to 200 pages or 8 MiB
per site. Its key covers the source configuration, parser revision, exact request
URL and representation headers. No POST, private, cookie-dependent, redirected
or unrecognized Vary response is reused. Each page still needs a paced request.
All pages are checked, even when page one is unchanged.

A missing, invalid or contradictory 304 triggers an unconditional request.
Potential misses after a reused page force full reconciliation before delisting.
An otherwise undetectably broken validator can delay updates until the weekly
full read. The scheduled operator can request one earlier with the
`--full-catalog` flag of `run_watch` (live traffic, skips staged prefixes too).
A bodyless validation does not replace the last good snapshot.

Compare `crawl_report` request totals, transferred response body bytes (including
robots, retries and detail requests, excluding headers), validated pages and
elapsed percentiles separately. Transfer sample counts exclude legacy runs.
The offline Tokko fixture produced 40 rows from 4 requests in both cases.
A cold read transferred 166,308 body bytes and a warm read 22 (robots only).
Mock transport disables pacing, so elapsed time there cannot predict live speed.
