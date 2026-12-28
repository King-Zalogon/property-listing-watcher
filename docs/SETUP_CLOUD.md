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
are applied automatically when they reach `main`.

> **GitHub Actions is retired (owner decision, 2026-10-08)**: the workflow above is disabled,
> so new migrations are applied by hand. When a promotion brings new files in
> `supabase/migrations/`, copy them to the clipboard in order (PowerShell, repo root):
>
> ```powershell
> Get-Content (Get-ChildItem supabase\migrations\<first-new>*.sql, ...) -Raw | Set-Clipboard
> ```
>
> and paste into Supabase → **SQL Editor** → **Run**. The laptop's push sends every new column
> right away, so apply them before (or right after) running the new code. Applied by hand,
> they aren't recorded in Supabase's migration history; don't run `supabase db push` on top
> without `supabase migration repair` first. The final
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
PW_OWNER_EMAIL=you@gmail.com                           # whose filters/triage this laptop mirrors (default: first viewer)
```

The service key stays in the laptop's `.env` and the GitHub Actions
`hosted-cycle` environment; never add it to Vercel. In shared mode, the portal
app grant controls viewer access; `PW_VIEWER_EMAILS` is only used for a
standalone project.

Then install and run the watcher from the repository root. This PowerShell
path uses standard Python 3.11 and does not require Conda; every command calls
the same virtual-environment interpreter explicitly:

```powershell
py -3.11 -m venv .venv
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Fill in the three `PW_*` values above in `.env`, save it, and install the locked
dependencies:

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -c "import sys; print(sys.executable)"  # should end in .venv\Scripts\python.exe
& $python -m pip install -r requirements.lock
& $python manage.py migrate
& $python manage.py cloud_check
& $python manage.py cloud_state seed # one-time: upload this laptop's full private DB checkpoint
& $python manage.py cycle --shared-state --trigger manual # first shared-state sync
```

If you use Conda already, you can keep that environment; install with
`python -m pip install -r requirements.lock` after activating it, then run the
same management commands with that environment's `python`.

If `cloud_check` reports missing `PW_SUPABASE_URL` or
`PW_SUPABASE_SERVICE_KEY`, re-open `.env` and add the values from the laptop
section above. Plain `cycle` remains available for local-only use. After
seeding shared state, use `cycle --shared-state` for both laptop and hosted
runs so they continue from the same checkpoint.

### Hosted schedule and manual run

> **Retired (2026-10-10).** GitHub Actions is off (owner decision, 2026-10-08), so the laptop is
> the only runner and `scheduled_run.bat` runs plain `cycle` on the laptop's `db.sqlite3`.
> `--shared-state` restored the cloud checkpoint over the local database at every run, wiping
> whatever was done by hand in between; it is now refused unless `PW_SHARED_STATE=1` (the hosted
> workflow sets it). The steps below only apply if a hosted runner is ever turned back on: then
> run `cycle --shared-state` once on the laptop first, so the checkpoint holds the latest state.


1. Run the one-time `cloud_state seed` command above on the laptop with the
   current, migrated database. It refuses to replace an existing checkpoint.
2. In GitHub, open **Settings → Environments → New environment** and create
   `hosted-cycle`. Restrict deployment branches to **Selected branches and
   tags → main**. This keeps the database credentials unavailable to branch
   runs.
3. Add these **environment secrets** to `hosted-cycle`:

   | Secret | Value |
   |---|---|
   | `PW_SUPABASE_URL` | The existing Supabase Project URL |
   | `PW_SUPABASE_SERVICE_KEY` | The existing secret/service-role key |

   These are the same values used in the laptop `.env`. Do not add them to
   Vercel or paste them into chat. Without both secrets, the hosted workflow
   skips with a notice. If the checkpoint has not been seeded, the run fails
   safely before crawling.
4. In **Actions → Hosted property cycle**, use **Run workflow** for an on-demand
   run. Choose **requests-only** to process the pending queue without crawling
   enabled sites; choose a request limit of 5 or 20. The scheduled run starts a
   full cycle once per day at 12:00 UTC.

GitHub Actions and the laptop use the same expiring Supabase lease. If one is
already running, the other waits or reports that the state is busy instead of
overwriting it. Pick one machine for routine scheduling to avoid redundant
crawls; either can run manually when needed.

Task Scheduler's `scheduled_run.bat` runs plain `cycle` (see the note above). If you use `.venv`, set **Program/script** to the full path
to `.venv\Scripts\python.exe` (for example,
`C:\path\to\property_watcher\.venv\Scripts\python.exe`), **Arguments** to
`manage.py cycle --shared-state --trigger scheduled`, and **Start in** to the
full repository path. For an on-demand laptop refresh, run
`& $python manage.py cycle --shared-state --trigger manual` in the PowerShell
session where `$python` is set as above. To process a large agency-list queue
without crawling enabled sites:

```powershell
& $python manage.py cycle --shared-state --no-crawl --request-limit 20 --trigger manual
```

**The web "Run now" button** (Menu, or the Sites page) needs a second scheduled task, because a
browser cannot start a process on the laptop: it leaves a request in
`run_requests` and `poll_run_requests` (every 5 minutes) picks it up and runs one
cycle. Create it once (Conda setup; for `.venv` point a task at
`.venv\Scripts\python.exe manage.py poll_run_requests` instead):

```powershell
$action   = New-ScheduledTaskAction -Execute "$PWD\scheduled_poll.bat" -WorkingDirectory "$PWD"
$trigger  = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable
Register-ScheduledTask -TaskName "PropertyWatcher poll" -Action $action -Trigger $trigger -Settings $settings
& $python manage.py cloud_check      # shows when the poller last checked in
```

The poller only works while the laptop is on; the button shows when it last checked
in. Hosted runs without the laptop are tracked separately.

The limit defaults to five and cannot exceed 20; repeat the command to process
the next batch.

## 5. Inviting and removing people (owner)

- **Invite:** grant the `property-listing-watcher` app to the person in Zalonline. They sign in, get the welcome page
  and create their first search; the next laptop sync computes their matches.
- **Remove:** revoke that grant in Zalonline (access ends at once). To erase them too, delete the account in
  Zalonline / Supabase Auth: their searches, matches, marks, notes and preferences cascade away; sites they suggested
  stay, without their name.
- **A person can erase their own data** from the Account page ("Delete my data"). For the owner the page explains
  that their searches and notes live on the laptop.
- **Watch the free tier:** `python manage.py cloud_check` shows the database size against 500 MB and warns past 80%.

Details: `docs/MULTI_USER.md`, "Privacy".

## Feedback (#303)

After promoting #303, apply `20261010140142_feedback_workflow.sql` once using the
manual migration procedure above. Keep `pw_feedback` outside exposed Data API
schemas. Existing app grants and credentials suffice. The viewer exposes only
personal feedback; trusted operators use `manage.py feedback` for review and
GitHub issue reconciliation. See [FEEDBACK.md](FEEDBACK.md) for commands, privacy
and activation checks.
