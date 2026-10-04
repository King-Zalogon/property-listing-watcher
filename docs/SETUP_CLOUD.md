# One-time setup: web viewer (Supabase + Vercel)

About 20 minutes, once. After this the laptop pushes results on every
scheduled cycle and the viewer is reachable from any browser.
Architecture: [CLOUD.md](CLOUD.md).

## 1. Supabase (database + login), free tier

1. For the Zalonline portal integration, use the existing Zalonline Supabase
   project so its Auth users and per-app grants also protect this viewer. A
   standalone installation can use its own free Supabase project. Save the
   **database password** privately.
2. **Project Settings → API Keys**: note the **Project URL**, the
   **publishable/anon** key, and the **secret/service_role** key.
   Also note the **Reference ID** (Project Settings → General).
3. In shared mode, use the Zalonline owner account already in Supabase Auth.
   In standalone mode, create a viewer under **Authentication → Users → Add
   user → Create new user**, with "Auto confirm user" ticked.
4. **Authentication → Sign In / Providers → Email**: turn off "Allow new users
   to sign up". Shared mode uses the portal's app grants; standalone mode only
   exposes rows to e-mails listed in `PW_VIEWER_EMAILS`.

## 2. Create the tables (GitHub Action, automatic from then on)

GitHub repo → **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Value |
|---|---|
| `SUPABASE_DB_URL` | Supabase Dashboard → **Connect** → **Session Pooler** → copy the connection URI and replace its password placeholder with the database password from step 1.1. URL-encode reserved characters in the password. Use the Session Pooler URI (IPv4, port 5432), not the direct database URI. |

Then **Actions → Supabase migrations → Run workflow**. Future schema changes
are applied automatically when they reach `main`. The final
`20261003000000_zalonline_integration.sql` migration restores the portal's
authenticated grants after the older standalone setup migration and gates the
viewer on the `property-listing-watcher` app grant. Run the full migration set
in order. (Alternative without secrets: paste each file of
`supabase/migrations/`, in order, into Supabase → SQL Editor → Run.)

Keep `SUPABASE_DB_URL` only in this repository's GitHub Actions secret store;
do not add it to Vercel or browser-facing environment variables. The migration
workflow connects directly through the Session Pooler, so it does not need a
Supabase Management API access token. After adding `SUPABASE_DB_URL`, the old
`SUPABASE_ACCESS_TOKEN`, `SUPABASE_PROJECT_REF`, and `SUPABASE_DB_PASSWORD`
repository secrets are no longer used by this workflow and can be deleted.

After deploying the viewer, register its Vercel URL in the portal:

```sql
insert into public.applications (slug, name, description, icon, url, is_enabled)
values (
  'property-listing-watcher',
  'Property Listing Watcher',
  'Private real-estate matches and listing history',
  '⌂',
  'https://YOUR-VERCEL-DOMAIN',
  true
)
on conflict (slug) do update set
  name = excluded.name,
  description = excluded.description,
  icon = excluded.icon,
  url = excluded.url,
  is_enabled = true;
```

## 3. Vercel (the web viewer)

1. <https://vercel.com> → **Add New → Project** → import this GitHub repo.
2. Framework preset: **Other** (the repo's `vercel.json` sets the build).
3. **Environment Variables**:
   - `SUPABASE_URL` = the Project URL
   - `SUPABASE_ANON_KEY` = the **publishable/anon** key (never the secret one;
     the build refuses it)
4. Deploy. Every push to `main` redeploys automatically.

## 4. The laptop

Add to `.env` (see `.env.example`):

```ini
PW_SUPABASE_URL=https://<ref>.supabase.co
PW_SUPABASE_SERVICE_KEY=<secret / service_role key>   # stays on this laptop only
PW_VIEWER_EMAILS=you@gmail.com                         # standalone fallback only
```

The service key stays on the laptop and is never added to Vercel. In shared
mode, the portal app grant controls viewer access; `PW_VIEWER_EMAILS` is only
used for a standalone project.

Then:

```powershell
conda activate property-watcher
pip install -r requirements.lock
python manage.py migrate
python manage.py cloud_check      # says exactly what's missing, if anything
python manage.py cycle            # first push; open the Vercel URL and sign in
```

Task Scheduler already runs `scheduled_run.bat`, which now runs the whole
`cycle` (pull web triage → process "Add a site" requests → crawl → push).
Twice a day is plenty; run `python manage.py cycle` any time for an on-demand
refresh. To manually process a larger queue without crawling already-enabled
sites, run `python manage.py cycle --no-crawl --request-limit 20`; each run is
bounded at 20 requests, so repeat it to take the next batch. The default remains
five requests per cycle.
