# Crawl etiquette and compliance (Issue #251)

What the crawler does to be a good citizen, and how to prove it.

## Pacing

- Global floor: one request at a time, at least `REQUEST_DELAY_SECONDS` (5 s) between any two (unchanged).
- Per host (`watcher/fetch/politeness.py`): the site's `Crawl-delay` is honoured (capped at 60 s so one host cannot
  eat the crawl budget); a 429, 5xx, network error or an answer slower than 10 s doubles the gap to that host (max 60 s),
  `Retry-After` is honoured (max 120 s), every healthy answer halves it back. It never goes below the floor.

## Register

```text
python manage.py compliance_register                       # markdown table, one row per site
python manage.py compliance_register --review "Site" --terms "what the terms say" --contact "who to write to"
```

Each site shows its robots decision and date (from the cached robots.txt), crawl-delay, your terms-of-use notes, the
last review date and a status (`reviewed`, `never reviewed`, `review overdue` after 180 days, `disabled`, `taken down`).
Read each site's terms once, then record it with `--review`.

## Takedown

```text
python manage.py takedown_site "Site"                     # dry run: says what would be deleted
python manage.py takedown_site "Site" --reason "..." --yes [--cloud]
```

Disables the site and deletes its listings with observations, duplicate flags, notifications and valuations,
properties left empty and geocodes nobody else uses. The site row stays (disabled) so a roster sync does not re-add
it, and the register records when and why. `--cloud` also removes the site from the Supabase copy (its listings and
prices cascade there). Refuses to run while a crawl holds the lock.

## The bot page

`web/bot.html` explains what the bot is and how to stop it. Set `PW_BOT_URL` to its public address (the viewer's
domain + `/bot.html`) and the User-Agent links to it.
