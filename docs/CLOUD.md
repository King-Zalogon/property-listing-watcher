# Cloud viewer architecture

```
 laptop (Windows, Task Scheduler 1-2x/day or on demand)        cloud
 ┌───────────────────────────────────────────────┐   push   ┌──────────────────────┐   read   ┌──────────────┐
 │ Django: crawl, onboard new sites, match, dedup │ ───────▶ │ Supabase Postgres    │ ◀─────── │ web viewer   │
 │ local UI at 127.0.0.1:8000                     │ ◀─────── │ (RLS: viewers only)  │ ───────▶ │ (Vercel)     │
 └───────────────────────────────────────────────┘  pull:   └──────────────────────┘  triage, └──────────────┘
                                                    triage,                            site requests
                                                    site requests
```

- **The laptop is the source of truth** for everything it crawls. It pushes a
  read copy (sites, listings with match data, price change points, runs) with
  the Supabase **service_role** key, which never leaves the laptop's `.env`.
- **The web viewer** signs in with Supabase Auth and can only read, plus write
  its own triage (seen / dismissed / note) and request a new site to watch.
- **Row-level security** gates every table on `public.viewers` (e-mails from
  `PW_VIEWER_EMAILS`, synced by the laptop), so an open sign-up reads nothing.
- **Triage** syncs both ways; the side that changed most recently wins. Sync
  always pulls before pushing.

Schema: `supabase/migrations/*.sql`. Sync: `watcher/cloud/`
(`python manage.py cloud_sync`).

## Local Supabase emulator (development / CI)

`watcher/devtools/cloudstack.py` runs a throwaway Postgres with Supabase's
roles and `auth.*` helpers stubbed, applies the migrations, starts PostgREST
and fronts it with a gateway speaking Supabase's `/rest/v1` + `/auth/v1` API.
Tests in `watcher/tests/test_cloud.py` run sync and RLS against it; CI requires
it (`PW_REQUIRE_CLOUDSTACK=1`). Needs a Postgres server and
`scripts/get-postgrest.sh` (Linux).
