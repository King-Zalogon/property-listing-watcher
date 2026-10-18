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
