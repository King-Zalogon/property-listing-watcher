# Roster sweep log

Running record of roster→DB triage sweeps (public `agencies.txt` candidates
dry-run against the private DB, then three-way triaged). Rejections are also
logged to Issue #20; this file is the in-repo summary. Newest first.

Each sweep runs a single shared, robots-respecting fetcher with a ≥5s throttle
between **every** request across the whole batch — which also satisfies the
shared-host discipline for any Xintel candidates (`xintelapi.com.ar`).

## From roster candidate to watched site

1. `sync_roster` (the in-app "Check for new agencies" button) diffs the public
   `agencies.txt` against Sites and `RosterCandidate` rows, and triages the new
   URLs live. Clean passes are onboarded by the add_site gates (Issue #108);
   the rest become `needs_review` or `rejected` candidates.
2. `needs_review` candidates are mirrored to the web viewer's `site_requests`
   (`source = 'roster'`) by `publish_candidates`; a human approves (fresh
   dry-run first) or rejects them.
3. Gap found: URLs in `batch_candidates.yaml` or a local roster file that no
   one had evaluated were in no queue. `manage.py queue_candidates` fills it:
   offline, no crawl, no Site created. It writes each new URL as a
   `needs_review` `RosterCandidate` (reason "Queued ... not evaluated yet"),
   skipping any URL already a Site (www/apex-insensitive) or a candidate in any
   status, at most `--limit` (default 10, max 50) per run; `--dry-run` writes
   nothing. No migration needed (existing status). Activation stays human.

## The automatic sweep (Issue #423)

A scheduled `cycle` ends with a sweep (`services/roster_sweep.py`): up to
`PW_ROSTER_SWEEP_PER_CYCLE` (5) sites in `PW_ROSTER_SWEEP_SECONDS` (900), after the
results were pushed, so it never delays them. **Run now** skips it. It uses the same
triage, quality gates, probation, robots.txt check, >=5 s gap and crawl lock as the button.

Order: roster URLs never checked, checks that did not finish (queued rows included),
then old verdicts, oldest check first.

| Stored verdict | Next check | Why |
|---|---|---|
| Not finished, or stopped by the button's 90 s cap | 1 hour (at once if only queued) | It says nothing about the site; the sweep allows 600 s. |
| DNS, TLS, timeout, 5xx | 1 hour | Often temporary. |
| No adapter, anomaly, failed gate | 1 hour | A better parser may read it now. |
| Parked: passes, but nothing in your barrios | 1 hour, at once if the enabled searches now cover it | Every enabled site adds time to every crawl. |
| robots.txt, 401, 403 | never | They refused us. |
| Approved or rejected by a person; already a Site (disabled or taken down too) | never | Your decision stands. |

An hour makes a candidate eligible for a future sweep. It does not start a sweep.
A re-check can only improve a verdict. Unattended rejections are not
posted to Issue #20; the Candidates page and `logs/watcher.jsonl` (`roster_check`) have them.

`python manage.py sync_roster --sweep --dry-run` lists what is due and contacts no agency site.

## Prompt #23 — batch 2 (32 user-added candidates), 2026-07-29 · LAPTOP-LD37CGUE

32 new URLs added to the roster from street-level recon. Roster 75→107; DB 21→27.
All 32 genuinely new (0 already-onboarded, 0 www/apex false-new). Sweep window
12:33:29→12:59:58 (~26.5 min, strictly sequential, non-overlapping per-site
windows). Full suite 232 passed; `manage.py check` clean; **no code changes**.

**Auto-approved + enabled (6)** — all cleared `add_site --auto-approve` gates
(known platform, complete enumeration, ≥1 listing with real minimal fields):

| Site | Platform | Listings | Target-nb sample |
|---|---|---|---|
| aylerpropiedades.com.ar | Xintel | 52 | Villa Urquiza, Belgrano |
| luisio.com.ar | Xintel | 194 | Belgrano, Coghlan |
| medranopropiedades.com.ar | Tokko | 39 | (none in sample) |
| shenk.com.ar | Tokko | 167 | Belgrano |
| varelainmobiliaria.com.ar | Tokko | 88 | Villa Urquiza |
| vivirpropiedades.com.ar | Tokko | 67 | Belgrano, Núñez, Saavedra |

The two Xintel candidates were processed in non-overlapping windows
(ayler 12:33:29–12:34:04, luisio 12:40:07–12:41:24) through the one throttled
fetcher — never parallel.

**Needs human review (7)** — genuinely ambiguous, not forced into approve/reject:

| URL | Platform | Reason | Recommendation |
|---|---|---|---|
| beitpropiedades.com.ar | Tokko | HTTP 200 + body but 0 cards parsed | 2nd Tokko theme / JS — Issue #22 class |
| zspropiedades.com | Tokko | HTTP 200 + body but 0 cards parsed | 2nd Tokko theme / JS — Issue #22 class |
| civilepropiedades.com.ar | Tokko | default catalog path 404s | find correct enumeration URL/slug |
| interwin.com.ar | Tokko | default catalog path 404s (JSON-LD present) | find correct enumeration URL/slug |
| baigunrealty.com | WordPress | JSON-LD + wp-json present | inspect JSON-LD for listing data → structured SiteConfig |
| brick.com.ar | other | JSON-LD present | inspect JSON-LD for listing data → structured SiteConfig |
| raulpita.com | other | JSON-LD + wp-json present | inspect JSON-LD for listing data → structured SiteConfig |

**Auto-rejected (19)** — logged to Issue #20:
- DNS does not resolve (4): irmarodriguez.com.ar, mpelachprop.com.ar, pelachpropiedades.com.ar, vypconpropiedades.com.ar
- TLS cert invalid on apex + www (3): gugliottaprop.com.ar, miltonpropiedades.com, nmrk.com.ar
- connection timeout (1): piedralba.com
- platform 'other', no adapter/preset (10): bankhouse.com.ar, beigel.com.ar, c21nimahaus.com.ar, chinmobiliaria.com.ar, danielcohenprop.com.ar, davidpeijovich.com.ar, inmobiliariavillanueva.com, naredopropiedades.com.ar, novellopropiedades.com.ar, oppel.com.ar
- platform 'wordpress', no structured path (1): sancarlosprop.com.ar

**Note on `miltonpropiedades.com` / `irmarodriguez.com.ar`:** suspected robots-disallowed
by earlier (out-of-codebase) recon — **refuted firsthand**. milton = TLS hostname mismatch,
irma = DNS non-resolution. Both clean reachability rejects, not access-policy rejects.
(Distinct from `miltonprop.com`, a different domain rejected in Prompt #18.)

**Match impact (honest):** the 6 new sites added 607 active listings, but **0 new matches**
under the sole enabled criteria (Villa Urquiza, sale, USD 45–85k, ≥35 m²) — total stays **9**
(all from pre-existing Hakim/cifre/valjor/silvanaruiz). The new sites' strength is
**Belgrano (145), Palermo (81), Núñez (36+), Coghlan (17)** — neighborhoods not in the active
criteria. They would start producing matches the moment criteria for those areas are enabled.
The fixed cross-site dedup (Prompt #21) surfaced **4 new pending duplicate flags** for review.

### Lobo Inmobiliaria (#462)

The owner approved this site. On the first eligible watch after a pending review,
the dedicated adapter registers it under the crawl lock and starts three probation
runs. Wait an hour after the last sample or watch attempt. No new timer is installed.
A rejected candidate or an existing disabled site stays untouched. On a fresh database
without a review, explicitly register and run it with:

```sh
python manage.py run_watch --site "Lobo Inmobiliaria"
```

The catalog and its same-origin script must both load. Sold and reserved properties
retain their statuses and are excluded from active matches. An invalid or empty
catalog cannot trigger delisting. The registry entry stays reserved from bulk
onboarding so the generic HTML detector cannot enable a duplicate.

### Manual review before registration

A `review_only: true` entry in `batch_candidates.yaml` is excluded from batch activation
and automatic roster checks. For Lobo Inmobiliaria, run from the project directory:

```sh
python manage.py review_candidate https://loboinmobiliaria.com/
```

The command records a pending candidate and checks robots.txt and the declared catalog
at most once per hour per local database, including failed attempts. Counts describe
the first page only. No listings or active Site are saved. Before lifting the review flag,
verify the sale scope, pagination, stable IDs, and the intended crawl schedule.

For sites using Lobo's format, set `catalog_script: "propiedades.php"` on a review-only
entry. The checker resolves the script path from the catalog HTML and requests only a
matching same-origin HTTPS script through the usual robots and pacing checks. If absent,
the normal HTML check applies. The script must contain a single `const PROPIEDADES` JSON
assignment. No JavaScript runs. Only available sales count toward price and type coverage.
The source's `codigo` identifies a publication and `id` builds its detail link.
A malformed script is a failed sample. Nothing is enabled or imported by this check.
