# Structural drift detection (Issue #250, first slice)

A parser that returns nothing is a late signal. Most redesigns show first in the *shape* of the page.

- Every crawl keeps a structural fingerprint of the **first catalog page** it reads (`watcher/fetch/shape.py`):
  HTML = `tag.class` tokens (generated class names like `css-1a2b3c` ignored) plus parent>child pairs; JSON = dotted
  key paths with list positions collapsed. No text, ids or prices are kept, so it does not change with the listings.
- `services/drift.observe` compares it with the site's baseline (`SiteDrift`). Below
  `WATCHER["DRIFT_MIN_SIMILARITY"]` (0.7, Jaccard) the site is **flagged** and a health alert says so ("STRUCTURE
  CHANGED"), once, with a recovery notice. On fixtures a class rename scores < 0.1 on every platform; two pages of the
  same site score > 0.95.
- It never pauses a site or blocks ingest. If the parser keeps passing every quality gate on the new structure for
  3 runs in a row, the new structure becomes the baseline and the flag clears; a run that fails the gates (the
  existing pause/repair flow) never counts toward that.
- Known limit: an extra wrapper element (`div > main > ...`) barely moves the score on purpose, since it rarely breaks
  a selector.

## Canary crawl (between full runs)

`python manage.py canary` reads the **first catalog page** of every enabled, unpaused site (plus its robots.txt),
records its structural shape and raises the same "STRUCTURE CHANGED" alert if it moved: a redesign shows up within
hours instead of at the next full run. It never writes listings. Same politeness as any crawl (robots.txt, honest
User-Agent, >= 5 s between requests, the crawl lock: it skips while a crawl is running). A canary parses nothing, so
it can never count toward adopting a new structure.

**To schedule it** (an owner step): Task Scheduler -> Create Task, trigger every 6 hours, action: run
`scheduled_canary.bat` in the project folder (like `scheduled_run.bat`). With 40 sites it takes about seven minutes
(two requests per site, 5 s apart).

## Proactive repair

The repair that used to wait for a paused or stale site also runs for a site that **still works** when both hold: its
structure is flagged and it is measurably degraded against its own history (`services/site_trends`). A replacement
config is only kept if it beats the current parse on evidence: it must recover at least 80% of what each degraded
metric lost, find at least 80% of the listings already stored, and pass the quality gates; then it is applied and the
site goes on probation like any repaired site. Otherwise nothing changes and the alerts stay.

Not yet (still in #250): the dashboard column for drift and the raw archive's retention policy.
