# Cloud viewer architecture

```
 laptop (Windows)                     cloud
 ┌─────────────────────────────┐      ┌──────────────────────────────────┐    ┌──────────────┐
 │ SQLite + shared-state cycle │ ◀──▶ │ Supabase Postgres                │ ◀── │ web viewer   │
 │ local UI / Task Scheduler   │      │ viewer copy + private DB state   │    │ (Vercel)     │
 └─────────────────────────────┘      └──────────────────────────────────┘    └──────────────┘
                                                    ▲
                                                    │ restore / cycle / checkpoint
                                      ┌────────────────────────────┐
                                      │ GitHub Actions (opt-in)    │
                                      │ scheduled or manual        │
                                      └────────────────────────────┘
```

- **Shared-state cycles** use the latest compressed SQLite checkpoint as the
  canonical crawler state. The laptop or hosted runner restores it, runs the
  existing cycle, then publishes a new version. A shared Supabase lease
  serializes the two machines; a run cannot start from an empty database.
- The viewer-facing copy (sites, listings with match data, price change points,
  runs) remains separate from the private full-state checkpoint. The latter is
  stored as versioned chunks in `crawler_state_*` tables, protected by
  service-role-only grants and RLS. The current and previous checkpoint are
  retained; SQLite data is not placed in a GitHub artifact, repository branch,
  or client bundle.
- The Supabase **service_role** key stays in the laptop's `.env` and the
  GitHub Actions `hosted-cycle` environment. It is never added to Vercel.
- **The web viewer** signs in with Supabase Auth and can only read, plus write
  its own triage (seen / dismissed / note), edit the search criteria (filters)
  and request a new site to watch. Its
  Add a site page can also import new URLs from the public
  `King-Zalogon/crumpled_paper_thrower` `agencies.txt` list into the pending
  request queue. Importing queues candidates only; the next shared-state cycle
  performs the existing polite dry-run and quality checks.
- **Row-level security** gates every table on the app's access check. When
  installed alongside Zalonline, the viewer uses `can_access_application` and
  the `property-listing-watcher` user/group grants. A standalone Supabase
  project keeps the `public.viewers` e-mail allowlist synced from
  `PW_VIEWER_EMAILS`.
- **Per-person data** (Issue #156): the filters (`search_criteria`), the seen/dismissed/notes
  (`triage`) and `user_state` belong to a person (`user_id = auth.uid()`); RLS lets each person read
  and edit only their own rows, and the owner column cannot be chosen or changed from the web. The
  catalog (sites, listings, price points, runs) stays shared. The laptop mirrors the **owner's** rows
  (`PW_OWNER_EMAIL`, default the first viewer, resolved with the service-only `user_id_for_email`
  function); if the owner has no account yet, triage and filters are skipped with a warning and
  retried. The migration gives existing rows to the portal owner (else the earliest viewer with an
  account) and refuses to run if rows exist and no owner can be found.
- **Per-person matches** (Issue #160): `public.user_matches(user_id, listing_id, searches[])` holds which
  listings match each person's searches; a person reads only their own rows and never writes them. Only
  membership and the search names depend on the person: the new flag, price change and area comparison are
  properties of the listing and are pushed for **every** active listing. The sync computes the owner's sets
  from the local searches and everyone else's from their cloud searches (one `merge_matches` per person,
  ~0.3 s for 21 people x 2 000 listings) and writes only the difference. `listings.is_match` / `searches`
  are still pushed (the owner's) until a later migration drops them.
- **Site submissions** (Issue #161): the crawler never fetches the local network. `fetch/netguard.py` refuses
  non-http(s) URLs, logins in the URL, ports other than 80/443, local/internal names and any address that
  is not public (loopback, private, link-local incl. 169.254.169.254, CGNAT, multicast, IPv4-mapped IPv6),
  and the Fetcher from `build_fetcher()` re-checks every redirect hop. In the database a member may have 5
  open requests and 20 per day, the same site cannot be open twice (normalised URL), a member withdraws only
  her own pending requests, and `site_requests` URLs must be plain web addresses. The owner (and the
  laptop's service_role) is exempt from the limits.
- **Roles** (Issue #162): *member* (own filters, matches, triage; submits sites; reads the catalog) and *admin*
  (decides sites that need review, applies or dismisses generated scraper configs, withdraws anyone's pending
  request, exempt from the submission limits). `public.is_admin()` = a viewer who is the owner (the account the
  laptop records in `sync_meta.owner_id` at every push, i.e. `PW_OWNER_EMAIL`) or, in the Zalonline project,
  has portal role `owner` or `admin`. Enforced in RLS; the page only hides the controls from members.
- **All listings, paged** (Issue #182): the viewer's All listings page does not download the catalogue. The
  functions `all_listings_page(...)` (filters, whitelisted sort, 25/50/100 rows, total, "matches my searches")
  and `listing_facets()` (neighborhood, site and property type counts) run as the caller, so RLS still
  decides what each person sees. Apply `supabase/migrations/20261229000000_explore_columns.sql` before
  deploying the Explore viewer for #445. Old clients can omit the optional `p_filters` argument.
  The date range includes both selected days in Buenos Aires time. No listing data is rewritten.
- **Sites page** (Issue #184): everyone sees the list of sites (name and address link to the agency) and when
  the laptop last synced; the Run now card, the paused-site banners and the run history are shown to admins only
  (and are not even requested for members). This is hiding in the page, not a database restriction.
- **Total cost** (Issue #237): the listing page adds the buyer's CABA closing costs (stamp tax, agency commission,
  notary) to the price and simulates a UVA mortgage (French system; first instalment, cash up front, income check).
  Pesos use the newest MEP quote the laptop pushes to `fx_latest` (one row per kind; viewers read it). Apply
  `supabase/migrations/20261024000000_fx_latest.sql` in the SQL Editor; until then the card shows USD only. The
  assumptions a person edits are kept in that browser (`localStorage`), never in the database. The loan and the
  first instalment are also counted in UVA, with the newest value `cycle` fetches from the BCRA at most once an hour
  (`UvaDaily`, after the crawl; an unreachable source is a warning) and pushes as the `uva` row of `fx_latest`
  (apply `20261025000000_fx_latest_uva.sql`; until then the UVA is left out with a note and the dollar still syncs).
- **Since your last visit** (Issue #159): per person, in `user_state` (`last_visit_at`, and `previous_visit_at` = the
  baseline: when the previous visit began; a load within 30 minutes of the last is the same visit). The Matches page
  counts the open matches that are new or whose price dropped after the baseline (`my_price_drops()`, from the price
  change points) and offers "show only these". A dismissed listing comes back among the open ones when its price
  drops after the dismissal.
- **Run now** (Issue #165): admins only (RLS, not just the page), every request records who asked
  (`run_requests.requested_by`), and two requests cannot follow each other within 5 minutes (the laptop's
  service_role is exempt: it only moves requests along). One request is open at a time. A run refreshes everyone's data.
- **Alerts per person** (Issue #164): the Matches tab shows how many of my open matches are new since my previous
  visit (`new_matches_since`, a count in the database). By e-mail, opt-in on the Account page (`user_state.prefs`):
  one digest per run, counts only (never an address, a price or a listing link), sent by the laptop (or the hosted
  runner) with its own SMTP settings (`PW_SMTP_*`) to the person's account e-mail (read with the service-only
  `email_for_user_id`). Someone who just opted in counts from that moment; nothing is sent when nothing is new; a
  failed delivery is retried next run (`digest_sent_at`, never writable from the web). The owner keeps the
  Windows toast / own e-mail alerts and is not in the digest.
- **Search cap** (Issue #158): at most 10 live searches per person, enforced by a trigger (the laptop's
  service_role is exempt). Other people's searches live only in the cloud; the sync reads them with
  `other_users_searches` (tolerant parser, skip-with-warning on bad rows, soft-deleted rows purged) for
  per-person matching (#160).
- **Triage** syncs both ways; the side that changed most recently wins. Sync
  always pulls before pushing.
- **Run now** (`run_requests`, Issue #125): the web inserts a pending request (one open
  at a time, a partial unique index); the laptop's `poll_run_requests` (Task Scheduler
  every 5 min, or `--loop`) stamps `sync_meta.last_poll_at`, claims the oldest pending
  request with a status-filtered PATCH (so two pollers can't both run it), runs one
  `cycle` and writes the outcome back. A busy crawl lock puts it back to pending; a
  request left `running` for 3 h is closed as an error.
- **Search criteria** (`search_criteria`, Issue #110) sync the same way, with
  `SearchCriteria.updated_at` locally and a trigger-set `updated_at` in the cloud.
  Searches created on the web take negative ids from a dedicated sequence (they can
  never collide with local ids); the laptop imports them under a real id and removes
  the negative row. A web delete is a soft delete (`deleted`), applied and then
  removed by the laptop. Pulling happens before the laptop computes matches, so an
  edit on the phone changes the matches on the next sync.
- **Sites needing review** (web requests the laptop couldn't auto-approve, plus
  the roster sweep's (`sync_roster`) needs-review candidates, published with
  `source = 'roster'`) are approved or rejected on the web or on the laptop's
  Candidates page. The web only records the decision; the laptop re-checks
  and applies it next cycle, and a decision taken on the laptop closes the
  web row on the next push.
- **Broken sites**: when the laptop generates a replacement scraper config for
  a site paused by a parse anomaly (`config_proposals`), the web's Sites page
  shows it with Apply / Dismiss. The web only records the decision; the next
  cycle's pull step carries it out before crawling.

Schema: `supabase/migrations/*.sql`. The final integration migration restores
the portal's authenticated table grants after the legacy standalone migration
and enables central app grants when the portal schema exists. Sync:
`watcher/cloud/` (`python manage.py cloud_sync`).

The hosted runner is opt-in. Seed its initial checkpoint from the existing
laptop database with `python manage.py cloud_state seed`; local scheduled runs
must then use `cycle --shared-state` too. The checkpoint tables are inaccessible
to authenticated viewers and are not part of the web sync API.

## Web viewer (`web/`)

A static, dependency-free single page (HTML + ES modules, no build step, no
CDN) that talks to Supabase's `/auth/v1` and `/rest/v1` APIs with `fetch`:
sign in, Matches (open/dismissed, search, sort, hide seen), All listings (every active
listing, with a neighborhood / site / matches filter, including "no neighborhood"), a listing page
with the price-history chart and notes, Searches (the filters), Sites, and
"Add a site", and the Account page (preferences, digest, and "Delete my data": the `delete_my_data()` RPC,
members only, see `docs/MULTI_USER.md`, "Privacy").
Deployed on Vercel (`vercel.json`): the build step `web/build-config.mjs`
writes `config.js` from `SUPABASE_URL` + `SUPABASE_ANON_KEY` and refuses a
service_role key. Strict security headers (CSP without inline scripts,
`connect-src` limited to Supabase, no framing, `noindex`).

Develop it locally with `python manage.py web_dev` (emulator + demo data,
sign in as `demo@example.com` / `demo-pass`); screenshot + audit it with
`python manage.py screenshot_ui --target web`.

## Local Supabase emulator (development / CI)

`watcher/devtools/cloudstack.py` runs a throwaway Postgres with Supabase's
roles and `auth.*` helpers stubbed, applies the migrations, starts PostgREST
and fronts it with a gateway speaking Supabase's `/rest/v1` + `/auth/v1` API.
The Python tests in `watcher/tests/test_cloud.py` keep the HTTP/PostgREST and
laptop-sync coverage. Database policy, quota, role, paging, and RPC contracts
also have isolated pgTAP tests in `supabase/tests/`; each test file opens and
rolls back its own transaction. Test users and JWT claims use transaction-scoped
`pg_temp` helpers plus `SET LOCAL ROLE`, leaving no helper extension or fixture
state installed in the app schema.

To run the database suite locally, install Node.js and Docker, then run:

```bash
npx --yes supabase@2.120.0 start \
  --exclude realtime,storage-api,imgproxy,kong,mailpit,postgrest,postgres-meta,studio,edge-runtime,logflare,vector,supavisor
npx --yes supabase@2.120.0 test db --local
npx --yes supabase@2.120.0 db lint --local --fail-on error
mapfile -t migrations < <(git diff --diff-filter=ACMRT --name-only origin/integration...HEAD -- 'supabase/migrations/*.sql')
if ((${#migrations[@]})); then
  npm exec --yes --package=squawk-cli@2.67.0 -- squawk --pg-version 17 "${migrations[@]}"
fi
npx --yes supabase@2.120.0 stop --no-backup
```

The `database` CI job runs the local Supabase database and pgTAP suite and lints
the schema. Squawk runs on migrations changed by a pull request (historical
migrations stay immutable). The separate Python cloudstack tests still require
a Postgres server and `scripts/get-postgrest.sh` (Linux); CI requires that stack
with `PW_REQUIRE_CLOUDSTACK=1`.
