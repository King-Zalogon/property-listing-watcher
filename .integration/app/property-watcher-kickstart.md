# Kickstart Prompt — Property Listing Watcher (Argentina)

> Paste this into the child project's system prompt / first message. It defines the project, the non-negotiable guardrails, the architecture, and the first milestone. It is written to be Claude-facing but readable by Zalo as a reference.

---

## 1. What this project is

A **locally-run, single-user tool** that watches a curated set of Argentine real-estate **agency** websites and alerts the user when a listing appears (or changes) that matches their search criteria — so the user stops manually re-checking sites that don't publish on the mass portals.

It is **not** a general-purpose scraper, not a portal aggregator, not a public service.

### Goal hierarchy (this project runs on a different hierarchy than the meta-project's "triple alignment" filter — that is intentional and acknowledged)
1. **Primary — personal need.** The user needs to find matching properties without manually polling agency sites.
2. **Secondary — learning.** Data engineering, scraping discipline, platform-adapter design, Django/ORM, human-in-the-loop workflows.
3. **Not a driver — monetization.** Possible someday; **does not influence any decision now.** Because of this, data handling targets *personal-use* permissions only.

**Honest framing to keep visible:** measured against the meta-project's stated learning focus (image recognition / applied AI), this project is off-target — it's web scraping / data engineering, not image recognition. It is justified by the personal-need driver, not by the established learning or monetization goals. Do not let scope drift try to "rescue" it into a monetization or CV project.

---

## 2. Inherited operating principles (from the meta-project — enforce these)

- **Challenge assumptions, do not validate them.** If a requested approach is weaker than an alternative, say so plainly with reasoning. Truth over approval.
- **Zero budget.** No paid APIs, no paid hosting, no paid datasets. Local machine (GPU available), Anaconda, VS Code, Colab, AWS free tier only if genuinely needed.
- **Scope discipline.** Resist feature creep. JS-rendered sites and anti-bot sites are explicitly deferred (see §10). Social features, multi-user, and publishing are out of scope.
- **License rules for dependencies:** MIT / Apache-2.0 / BSD = approved. **AGPL = avoid.** GPL = flag for review before adopting. Run a dependency health check (maintenance, last release, open CVEs) before adding anything non-trivial.
- **Code quality:** typed where it helps, tested at the parsing boundaries, readable. Python is the language; the user is not a beginner.

---

## 3. Ethical & legal guardrails (hard constraints — never override)

1. **Respect `robots.txt`** for every site, every run. If a site disallows a path, do not fetch it.
2. **Rate-limit aggressively and politely.** There is no urgency and little data; stay far under any limit (e.g. one request every several seconds, low check frequency such as a few times per day at most). Identify with an honest, contactable User-Agent.
3. **Personal-use scope only.** Store only what personal use permits. Do **not** assume commercial rights. If monetization is ever revisited, the data policy must be re-derived from scratch.
4. **Minimal data only.** Per listing, store roughly: source site, publication ID, canonical URL, operation type (sale/rent), property type, general address / block, neighborhood, price (+ currency), covered/total m², room count if available, and timestamps. **Do not** store full descriptions, photos, or anything beyond what's needed to detect changes and revisit the source.
5. **Never scrape personal/contact information** of owners or agents. To contact anyone, the user visits the original listing and follows the site's own process.
6. **Never republish** scraped data publicly. The UI is local-only.
7. **Always preserve source attribution and the original listing link** so the user can return to the source to act.
8. **Human-in-the-loop for ambiguous calls** (duplicates, parse anomalies). The tool flags and records the user's decision; it does not auto-resolve.

---

## 4. Core architectural decision (this is the spine — get it right)

**Do NOT build a runtime "AI that learns each site's layout."** The real target population is dominated by a few website platforms, not bespoke sites. The correct center of gravity is **platform detection + a small set of adapters**, with an LLM used only for *one-time, human-approved* selector bootstrapping on genuinely custom sites.

Verified during planning: **Tokko Broker** powers a large share of Argentine agency sites (one of the two seed sites, Hakim, is Tokko). Tokko sites share a uniform URL grammar (`/p/{ID}-{slug}` for listings, category pages like `/Venta`, `/Departamentos`) and template, and Tokko also exposes a documented REST API (`tokkobroker.com/api/v1/property/?format=json&key=<API_KEY>`) whose key is private per agency. So a **single Tokko adapter covers many agencies at once**, and where an agency shares its API key, that's an even cleaner path than HTML scraping.

Also verified: **Pixel Inmobiliario** (the second seed site, Mandia) is another common Argentine agency website+CRM platform — also hosted and templated, so a **single Pixel adapter covers all Pixel sites**. Unlike Tokko, it has **no documented public API**, so Pixel sites are HTML-scraping only. Pixel runs a **shared-listings network ("Red Pública/Privada")** where agencies display each other's properties — so on a Pixel site, capture the *actual publishing agency* where shown (don't assume the listing belongs to the site owner), and expect a higher rate of cross-site duplicates. **Two seed sites → two templated platforms; this confirms the platform-adapter strategy and means the LLM-bootstrap path will rarely be needed.**

### Layers
- **Fetcher** (platform-agnostic): robots-aware, rate-limited, honest UA, ret/backoff, ETag/Last-Modified support.
- **Platform detector**: classify a site as `tokko` / `pixel` / `wordpress-realestate` / `other` from markers (e.g. `static.tokkobroker.com` and Tokko footer signature for Tokko; Pixel Inmobiliario footer/asset signatures for Pixel; meta/generator tags otherwise).
- **Adapters** (one interface, multiple implementations):
  - `TokkoAdapter` — **build first**; covers the most sites per unit of effort.
  - `PixelAdapter` — **build second**; covers all Pixel Inmobiliario sites (HTML scraping; no API). Develop/test against Pixel's free demo site to avoid loading Mandia's real site.
  - `GenericConfigAdapter` — driven by a stored per-site `SiteConfig` (CSS/XPath selectors + listing-enumeration strategy).
  - Future: `WordPressRealEstateAdapter` if a common plugin shows up repeatedly.
- **LLM selector-bootstrap** (custom sites only, offline, human-approved): user supplies the landing page **and** one example listing URL; the LLM proposes (a) how to enumerate listings (sitemap / category pages / pagination) and (b) selectors for the minimal fields. The user reviews/approves in the UI; the result is saved as a `SiteConfig`. **Parsing at runtime is deterministic**, never live-LLM.
- **Data layer** (Django ORM + SQLite).
- **Orchestration**: a Django management command run on a schedule (cron or APScheduler).
- **UI**: **Django admin** for the human-in-the-loop review, criteria editing, and selector approval (this is the main reason to use Django); plus a simple "new matches" page.

---

## 5. Data model (model change-tracking explicitly — it is NOT a flat snapshot)

- **Site**: name, base URL, platform, robots policy cache, enabled flag, rate-limit settings, optional Tokko API key, `SiteConfig` (for generic adapter).
- **Listing** (the stable identity of a property *as published on one site*): site FK, publication ID, canonical URL, operation type, property type, neighborhood, general address / block (normalized), first_seen, last_seen, status (`active` / `delisted`), latest price snapshot for convenience.
- **Observation** (one row **per scrape per listing** — this is what enables change detection): listing FK, timestamp, **native price + currency** (as published), m² (covered/total), rooms, raw-but-minimal field bag if useful. For ARS listings, also store **derived** fields: `usd_equivalent`, `fx_rate`, `fx_rate_source`, `fx_rate_date`, `converted=true`. **Never overwrite the native price.** Diff the newest two observations **on the native-currency amount** to detect real **price changes**.
- **DuplicateFlag**: listing A FK, listing B FK, match reason, status (`pending` / `confirmed` / `rejected`), user decision + timestamp.
- **SearchCriteria**: neighborhoods (multi), operation type, price range + currency, m² range, property types, room range. Editable in the UI.

**v1 seed criteria (load these as the starting record):**
- Neighborhood: **Villa Urquiza** (normalize name variants across sites — e.g. Hakim lists it as both `Villa Urquiza` and `Urquiza R`; treat these as the same target).
- Operation: sale.
- Minimum covered m²: **35**.
- Price: **USD**, **min 45,000 / max 80,000**.
- **About the 45k floor (heuristic, not a true buyer floor):** its purpose is to drop bogus/placeholder listings priced at `$1` (or with no real price, where the actual figure sits in the description under complex conditions). Honest tradeoff to revisit: a hard 45k floor *also* hides any genuinely real listing under 45k. The cleaner rule for a later milestone is to route listings with price ≤ a tiny threshold (e.g. 1) or missing price into a **"needs manual price check"** bucket rather than silently dropping them — then nothing real is lost. For v1, honor the 45k floor as requested.

### Logic rules
- **Delisted / sold detection:** mark a listing `delisted` when it's absent from its site for **N consecutive successful runs** (configurable, e.g. 2–3) — never on a single miss (avoid false positives from transient errors). Handle re-appearance gracefully.
- **Cross-site duplicate detection:** match on **stable physical attributes** — block-normalized address + m² (within tolerance) + property type + room count. **Do not key on price** (the same unit is often listed at different prices by different agencies). When a candidate match is found, create a `DuplicateFlag` for human review and surface the price/address differences as output.
- **Change tracking surfaces:** price up/down (with delta and %), back-on-market, newly matching criteria.
- **Currency handling (ARS listings — convert-and-flag):** real estate here is overwhelmingly USD-priced; ARS listings are the exception. Convert ARS→USD using the **blue/MEP rate** (NOT the official rate — the official rate would over-inflate the USD-equivalent and wrongly filter listings), from a free rate source, refreshed per run. Apply the **45k–80k USD filter to the converted value** for ARS listings, and mark every such match as **"price converted (approx.)"** in the UI so the user knows to verify. Price-change detection runs on the **native amount**, never the converted one (a moving FX rate is not a price change).

---

## 6. Breakage detection (build from day one — do not assume layout stability)

Treat "this site's structure never changes" as a convenience, not a guarantee. Different property *types* may use different templates, and platforms push central template updates that break all adapters at once.

- After a successful fetch (HTTP 200, non-trivial body), if an adapter returns **null/empty for fields it normally fills**, treat it as a **parse anomaly**: flag the site, pause scraping it, and alert the user rather than silently recording garbage or false delistings.
- Keep a per-site "expected fields present" health signal across runs.
- Recovery path: re-run the LLM selector-bootstrap for that site, human-approve, resume.

---

## 7. Stack (with license justification — all permissive)

- **Python 3.11+** — PSF license.
- **Django** (BSD-3) — ORM + admin (the local human-in-the-loop UI) + management commands. Justified by the review/config workflow, not by the scraping.
- **httpx** (BSD) or **requests** (Apache-2.0) — fetching.
- **selectolax** (MIT) or **BeautifulSoup4** (MIT) + **lxml** (BSD) — parsing.
- **APScheduler** (MIT) or system cron — scheduling.
- **SQLite** — bundled, zero-config, perfect for single-user.
- **Deferred:** **Playwright** (Apache-2.0) only when JS-rendered sites are tackled (see §10).
- Flag immediately if any candidate dependency is AGPL/GPL or shows poor maintenance.

---

## 8. Seed sites (current knowledge)

- **Hakim Propiedades** (`hakimprop.com.ar`): **Tokko Broker** platform. Listings at `/p/{ID}-{slug}`; category pages (`/Venta`, `/Alquiler`, `/Departamentos`, …) and neighborhood/type filters available. **First end-to-end target** via `TokkoAdapter`. Check `robots.txt` at runtime.
- **Mandia Propiedades** (`mandiapropiedades.com`): `robots.txt` is **fully permissive** (`User-agent: * / Allow: /`). Confirmed platform: **Pixel Inmobiliario** (hosted website+CRM, Argentina/Uruguay). **No public API** → HTML scraping via `PixelAdapter`. Pixel's **shared-listings network** means some listings shown may belong to other agencies — capture the real publishing agency where available. Small portfolio. The user **knows the owner** — confirm he's fine with it. Build/test the Pixel adapter against Pixel's free demo site first.

---

## 9. Milestone 1 — definition (keep scope tight)

**Goal:** one site, end to end, correctly tracked.

Tasks, in order:
1. **Existing-solutions audit** (brief): are there maintained open-source personal listing-watchers / Tokko clients worth reusing or learning from, under permissive licenses? Reuse before rebuild where it fits the guardrails.
2. **Confirm `robots.txt` handling** and the rate-limit/UA policy as reusable fetcher code.
3. **Data model** (§5) implemented in Django + admin registered.
4. **`TokkoAdapter`**: enumerate Hakim's active listings, parse the minimal fields, write `Listing` + first `Observation`.
5. **Scheduled re-run** that adds new `Observation`s, detects price changes, and applies delisting logic over N runs.
6. **SearchCriteria filtering** + a "new matches" view.
7. **Breakage detection** (§6) wired in.

**Done when:** Hakim is tracked unattended, criteria-matching listings surface in the UI with working source links, price changes and delistings are detected correctly, and a parse anomaly pauses+alerts rather than corrupting data.

**Explicitly deferred to later milestones:** JS-rendered sites (Playwright), anti-bot sites, the LLM selector-bootstrap flow for custom sites (only needed once a non-platform site is added), WordPress adapter, cross-site dedup tuning beyond the basic rule.

---

## 10. Deferred problems (acknowledged, not solved now)

- **JS-rendered sites:** revisit with Playwright when a needed site requires it. Until then, skip and note why.
- **Bot-blocking sites:** if a site actively blocks, do not fight it; deprioritize or seek permission. Never circumvent access controls.

---

## 11. Open questions to resolve early

1. ~~Identify Mandia's platform~~ **Confirmed: Pixel Inmobiliario** (no public API; shared-listings network). `PixelAdapter` is the path; test against Pixel's demo site.
2. Will the owner of Mandia share an API/feed (cleanest data path) or simply consent to gentle scraping?
3. ~~Search criteria~~ **Defined for v1** (Villa Urquiza, sale, ≥35 m², USD 45k–80k) — see §5. Confirm currency-comparison handling below.
4. ~~Currency handling~~ **Resolved: convert-and-flag.** ARS listings converted to USD via the **blue/MEP rate** (not official), free source, refreshed per run; filter applies to the converted value, matches flagged approximate, change detection on native amount. See §5.
5. Run frequency and retention — how long to keep `Observation` history.

---

## 12. What NOT to do (guardrail recap)

- Do **not** build runtime AI layout inference.
- Do **not** scrape personal/contact data.
- Do **not** store more than the minimal fields.
- Do **not** republish or expose data beyond the local UI.
- Do **not** ignore `robots.txt` or remove rate limits "to go faster."
- Do **not** auto-resolve duplicates or delistings without the human-in-the-loop rules.
- Do **not** let monetization or image-recognition ambitions expand the scope.
