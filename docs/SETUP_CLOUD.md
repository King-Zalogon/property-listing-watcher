# One-time setup: web viewer (Supabase + Vercel)

About 20 minutes, once. After this the laptop pushes results on every
scheduled cycle and the viewer is reachable from any browser.
Architecture: [CLOUD.md](CLOUD.md).

## 1. Supabase (database + login), free tier

1. Create a project at <https://supabase.com> (region: São Paulo is closest).
   Save the **database password** you choose.
2. **Project Settings → API Keys**: note the **Project URL**, the
   **publishable/anon** key, and the **secret/service_role** key.
   Also note the **Reference ID** (Project Settings → General).
3. **Authentication → Users → Add user → Create new user**: your e-mail and a
   password, with "Auto confirm user" ticked. That's your viewer login.
4. Recommended: **Authentication → Sign In / Providers → Email**: turn off
   "Allow new users to sign up" (data is protected either way: only e-mails
   in `PW_VIEWER_EMAILS` can read anything).

## 2. Create the tables (GitHub Action, automatic from then on)

GitHub repo → **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Value |
|---|---|
| `SUPABASE_ACCESS_TOKEN` | supabase.com → Account → Access Tokens → Generate |
| `SUPABASE_PROJECT_REF` | the Reference ID from step 1.2 |
| `SUPABASE_DB_PASSWORD` | the database password from step 1.1 |

Then **Actions → Supabase migrations → Run workflow**. Future schema changes
are applied automatically when they reach `main`.
(Alternative without secrets: paste each file of `supabase/migrations/`, in
order, into Supabase → SQL Editor → Run.)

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
PW_VIEWER_EMAILS=you@gmail.com                         # the login from step 1.3
```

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
refresh.
