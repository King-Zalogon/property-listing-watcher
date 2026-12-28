# Raw snapshots and offline replay (Issue #223)

When a site breaks, the fastest fix starts from the real bytes it served. Each crawl keeps its pages in memory
(`CrawlTelemetry.pages`); `ingest_site` writes them to `snapshots/site-<id>/good.json.gz` after a clean, complete run
and to `failed.json.gz` after a parse anomaly or a failed quality gate. A new snapshot replaces the previous of its kind.

## What is kept, and what is not

The snapshots are **local diagnostics**: the folder is git-ignored, never pushed to the cloud, and capped at 12 pages,
600 KB per page and 3 MB per snapshot. Before anything is written the pages are scrubbed
(`fetch/snapshots.scrub`): links to mail, phone and WhatsApp, e-mail addresses, numbers after "tel / cel / whatsapp",
contact-like JSON keys, and every free-text block over 160 characters (descriptions) are removed or cut. Titles,
prices, addresses, ids and the page structure stay: that is what a parser reads. One consequence: attributes that
the scraper extracts from a description (expensas, age...) may not reproduce in a replay.

`PW_SNAPSHOTS=0` turns it off; `PW_SNAPSHOT_DIR` moves the folder.

## Using them

```text
python manage.py replay_snapshot "Site" --kind failed          # what the adapter makes of the stored pages (offline)
python manage.py replay_snapshot "Site" --kind failed --to-fixtures site_broken   # keep them as test fixtures
```

`replay_snapshot` answers every request of the adapter from the snapshot (`SnapshotClient`, same `get` / `post_json`
as `SiteClient`), prints the listings found, `complete`, anomaly and the quality verdict, and writes nothing to the
database. With `--to-fixtures` the pages land in `watcher/tests/fixtures/` next to a `.manifest.json`;
`snapshots.client_from_manifest(path)` turns them back into a client for a regression test.

## Catalog restart (#411)

Run `python manage.py migrate` before the next local crawl. Migration 0044 adds
local staging and receipts. Existing listings and the cloud schema are unchanged.
After a budget interruption or process exit, the next ingest reads the first and
last staged pages again under normal site policy. A changed cursor, page anchor,
adapter revision, spec, filter or expired prefix restarts discovery. Interior pages
may be up to six hours old. If any previously present publication is absent, each
skipped page must match a fresh read before absence can count. A resumed walk
never replaces the last good raw snapshot with a partial capture.

Staging holds at most 200 consecutive nonempty pages and 8 MiB of normalized
page data per site. Larger walks continue live. Receipts are keyed by site and
WatchRun and committed with listing changes. Replaying that run is idempotent.
A new WatchRun is a new observation. Bump `platforms.catalog.REVISION` when
changing parser semantics. Offline raw replay has no journal.
