# Roster sweep log

Running record of roster→DB triage sweeps (public `agencies.txt` candidates
dry-run against the private DB, then three-way triaged). Rejections are also
logged to Issue #20; this file is the in-repo summary. Newest first.

Each sweep runs a single shared, robots-respecting fetcher with a ≥5s throttle
between **every** request across the whole batch — which also satisfies the
shared-host discipline for any Xintel candidates (`xintelapi.com.ar`).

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
