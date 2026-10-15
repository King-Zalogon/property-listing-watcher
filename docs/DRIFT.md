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

Not in this slice (still in #250): canary crawls between runs, adaptive selector relocation, golden contracts per
site and the raw page archive.
