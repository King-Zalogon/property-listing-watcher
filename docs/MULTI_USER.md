# Multi-user Property Watcher: design record

Status: **proposed** (Issue #154, epic #153). Each decision is marked **Decided** (owner said so),
**Proposed** (my recommendation; changes need a note here) or **Needs owner** (only the owner can answer).

## Goal

Zalonline already signs people in. That login should be enough for Property Watcher to know who
you are and load your preferences. The list of agency sites stays shared and collaborative (anyone
can submit a site); every person has their own search criteria, matches, seen/dismissed flags,
notes and alerts. Built on Supabase + Vercel, no new infrastructure.

## Today (single tenant)

- One Supabase project, shared with Zalonline. `is_viewer()` gates every table on the
  `property-listing-watcher` app grant (`can_access_application`), or on `public.viewers` when standalone.
- `search_criteria`, `triage` and `listings.is_match / searches / is_new / price_change_pct /
  vs_area_pct / area_*` are global: the laptop computes matches for **one** criteria set and pushes them.
- The viewer has its own sign-in form (same Auth users as Zalonline, but a separate session on another origin).
- The crawler is one shared, polite resource (>=5 s between requests, one crawl at a time).

## Decisions

| # | Topic | Decision | Status |
|---|---|---|---|
| 1 | Identity | `auth.uid()` of the shared Supabase project. No second account system. | Decided |
| 2 | Shared data | `sites`, `listings` (user-independent facts), `price_points`, `runs`, `site_requests` (with submitter). | Proposed |
| 3 | Per-user data | criteria, matches (`user_matches`), triage + notes, `user_state` (last visit, prefs). | Proposed |
| 4 | Matching | Stays in Python (`services/matching.py`, one tested implementation). The sync step (laptop or hosted cycle, both hold `service_role`) runs it once per user and pushes `user_matches`. The web only reads. | Proposed |
| 5 | Local Django app | Stays the owner's single-user view; the owner is `PW_OWNER_EMAIL`. | Proposed |
| 6 | SSO | Supabase Auth as an OAuth 2.1 / OIDC server, Zalonline as the identity provider, the viewer as a PKCE client (tokens are Supabase JWTs, so RLS is unchanged). Fallbacks: custom domain with a shared cookie, or a URL-fragment handoff. Needs a spike in the Zalonline project first (#155). | Proposed |
| 7 | Roles | `member` (own data, submit sites, read shared data) and `admin` (approve sites, apply configs, disable sites, cancel runs), from Zalonline's grants; standalone: `PW_OWNER_EMAIL` is admin. Enforced in RLS, not only in the UI. | Proposed |
| 8 | Alerts for others | In-app "new for me" counter plus an opt-in e-mail digest: one per run per user, counts only (same rule as #144), never listing details. The owner's Windows toast stays. | Proposed |
| 9 | E-mail provider | The laptop's own SMTP settings (`PW_SMTP_*`, already used for the owner's alerts): no new service or secret. Decided in #164. | Decided |
| 10 | Zalonline changes | Authorization/consent page and client registration live in the Zalonline repo; I only see this repo. | **Needs owner** |
| 11 | What admins can read | Admins do not read other people's notes or criteria through the UI. | Proposed |

## Limits (numbers to confirm)

Supabase free tier: 500 MB database, 50 000 monthly active users, 5 GB egress. Property Watcher's rows
are small, so the binding limit is people-per-crawler politeness, not storage.

| Limit | Proposed |
|---|---|
| Searches per user | 10 |
| Pending site submissions per user | 5; 20 submissions per day |
| Note length | 2 000 characters (the existing database CHECK on `triage.note`) |
| Run now | one open request globally, at least 15 min between runs, 3 per user per day |
| Users at the start | tens; re-check `user_matches` volume after #160 with a 20 users x 2 000 listings measurement |

All limits are enforced in the database (triggers / RLS), not only in the UI.

## Data model sketch

```text
shared:   sites, listings, price_points, runs, site_requests(+requested_by), config_proposals
per user: search_criteria(+user_id), triage(listing_id, user_id), user_matches(user_id, listing_id, ...),
          user_state(user_id, last_visit_at, prefs jsonb)
```

Backfill: existing criteria/triage rows go to the owner (looked up by `PW_OWNER_EMAIL` in `auth.users`;
the migration must be safe when that user does not exist yet). Per-user rows reference
`auth.users on delete cascade`, so removing a person in Zalonline removes their data.

## Threat model

| Threat | Control |
|---|---|
| One user reads or edits another's rows | RLS `user_id = auth.uid()` on every per-user table; CI guard that fails on a table without RLS, an `anon` grant, or an unscoped policy; two-user isolation tests |
| Submitted site URL turns the laptop/runner into a proxy (SSRF: LAN, localhost, cloud metadata) | http(s) default ports only; block private/loopback/link-local ranges; resolve DNS and re-check the IP and every redirect; response size/time caps (#161) |
| Abuse of the shared crawler | one crawl at a time, global gap between runs, per-user caps (#165) |
| Tokens leak through URLs or logs | authorization code + PKCE, `state` checked, exact redirect URIs, nothing in query strings, nothing in logs (#155) |
| XSS through notes or listing text | text-only rendering (`el()`), length caps, CSP already in `vercel.json` |
| Secret exposure | `service_role` only on the laptop and in the GitHub `hosted-cycle` environment; secret scanning + push protection; `SECRET_KEY` from the environment |
| Privilege escalation to admin | `is_admin()` from the portal grants, enforced in RLS; admin actions logged |

## Accepted risks

- **DNS rebinding in the crawler guard** (`fetch/netguard.py`): the host is resolved when the URL (and each
  redirect hop) is checked and again when the HTTP client connects. A hostile DNS server could answer
  differently the second time. Pinning the connection to the checked address would close the window; it is
  a larger change and the crawler holds no secrets reachable from a LAN device, so it is accepted for now.
- **The owner is exempt from submission limits** (`is_pw_owner()`): the agencies.txt import queues hundreds
  of URLs. #162 replaces this with a real admin role.

## Security checklist (Issue #167, blocks the first invitation)

- [x] CI guard for RLS (derived from the migrations) plus the two-user isolation tests (#157, #167); [ ] Supabase Security Advisor run once (owner)
- [x] Per-user ownership with `on delete cascade` (#156)
- [ ] SSO with PKCE and `state` (#155)
- [x] SSRF protection on submitted URLs (#161)
- [x] Quotas in the database: searches (#158), submissions (#161); [x] Run now (#165)
- [x] Admin-only actions in RLS (#162)
- [x] Notes rendered as text, length-capped (2 000), UI asks not to enter personal data
- [x] `SECRET_KEY` from the environment (`PW_SECRET_KEY`, `cloud_check` warns); [ ] secret scanning / push protection (needs GitHub Advanced Security on a private repo: owner); [ ] service_role rotated if in doubt (owner)
- [ ] Old DB backup removed from git history (done 2026-10-04; password rotated, sessions cleared)

## Rollout order

Each step ships on its own and keeps the single-owner setup working.

1. Design (this document) and the multi-user test harness (#157)
2. Per-user schema + RLS + backfill (#156)
3. Per-user criteria (#158), triage and last visit (#159), matching (#160)
4. Site submissions hardening (#161), roles (#162)
5. SSO (#155) once the Zalonline side exists; onboarding (#163), alerts (#164), shared Run now (#165)
6. Privacy, quotas, deletion (#166). No `PW_MULTI_USER` flag: steps 2–5 shipped without one, each keeping the
   single-owner setup working, so a flag would only guard code that is already live.

Rollback: every migration is additive until the old columns are dropped in a separate, later migration. The #166
migration (`20261007000000_delete_my_data.sql`) only adds two functions: rolling back is
`drop function public.delete_my_data(); drop function public.cloud_usage();`.

## Privacy: what is stored, who sees it, how to leave (#166)

| Data | Who sees it | Deleted by |
|---|---|---|
| Shared catalog: sites, listings, price points, runs | every person with access | the laptop (delisting) |
| Your searches, matches, seen/dismissed marks, notes, preferences (`search_criteria`, `user_matches`, `triage`, `user_state`) | only you (RLS `user_id = auth.uid()`) | **Delete my data**, or removing your account |
| Sites you suggested (`site_requests`) | admins; you see your own | kept for everyone, detached from you (`requested_by` set to null) |

No contact data, descriptions or photos are stored for anyone (the minimal-data rule); notes are text, capped at 2 000
characters.

- **Delete my data** (Account page, members): type the confirmation word, and `delete_my_data()` removes your
  searches, matches, marks, notes and preferences and detaches your site suggestions. Nobody else's rows change.
  The owner gets an explanation instead: the owner's searches and notes mirror the laptop, so they are deleted in
  the local app (a cloud delete would come back at the next sync).
- **Removing a person** (owner): revoke the `property-listing-watcher` grant in Zalonline (they lose access at once),
  and delete the account in Zalonline / Supabase Auth if they should be gone entirely: every personal row cascades
  (`on delete cascade`, tested), their site suggestions are detached (`on delete set null`).
- **Inviting a person** (owner): grant them the `property-listing-watcher` app in Zalonline. They sign in, see the
  welcome page and create their first search; the next laptop sync computes their matches.
- **Free tier**: `python manage.py cloud_check` prints the database size against the 500 MB limit (the service-only
  `cloud_usage()`) and the largest tables, and warns past 80%.

## First login

The welcome, the guided first search and the Account page live in `web/onboarding.js` and `web/i18n.js` (Spanish by
default, English on request). `DemoCloud` has a newcomer with access and no searches (`DEMO_NEWCOMER`) so the state is
covered by tests; the `welcome`, `start` and `account` pages are in the screenshot audit.

## Questions for the owner

1. E-mail provider for the opt-in digest (decision 9).
2. Who can change the Zalonline project (OAuth server, consent page, client registration) and when (decision 10).
3. Confirm or change the limits above and decision 11.
