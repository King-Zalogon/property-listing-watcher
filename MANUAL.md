# Property Watcher — User Manual

A task-by-task guide for daily use. For the design overview and architecture, see
`README.md`. Every command below has been verified against the current code.

> **Update (2026-10-10):** the scheduled task runs plain `cycle` on the laptop's database;
> `--shared-state` (below) is refused unless `PW_SHARED_STATE=1`, because it restored the cloud
> checkpoint over local work. Use `cycle` wherever this manual says `cycle --shared-state`.
>
> **Update (2026-10-09):** the recommended environment is now the project's own `.venv`
> (`setup.bat` creates it; see README "Setup"). The `.bat` files use `.venv` when it exists and
> fall back to the conda env described below, so everything here still works with conda.

The tool runs in a **conda environment named `property-watcher`**. On this
machine that's Miniconda at `C:\Users\Gin\miniconda3`, but the `.bat` files
**auto-detect** the conda install on whichever machine they run on (see
`_env_locate.bat`) — you shouldn't normally need to edit a path by hand. If
you're setting up a **second machine** (e.g. a laptop), skip to
**["Setting up a new machine"](#10-setting-up-a-new-machine)** below instead of
following section 1 verbatim — it covers the parts that differ (cloning, a
fresh `.env`, and the single-active-scheduler rule). This project runs on
**native Windows on each machine, not WSL2** — see
`docs/MULTI_DEVICE_WORKFLOW.md` §2's project-specific override note if you're
coordinating work across machines with Claude.

In any terminal, activate it first:

```powershell
C:\Users\Gin\miniconda3\condabin\conda.bat activate property-watcher
```

If you use the double-click launcher (below), you don't need a terminal at all for
everyday use.

---

## 1. First-time setup (once)

**Run `setup.bat`** (double-click it in the project folder). It creates the
`property-watcher` conda environment, installs dependencies, runs migrations, and
prompts you to create your admin login — all in one step. Safe to re-run later
(it skips env creation if it already exists).

Equivalent manual steps, if you'd rather run them yourself:

1. Create the environment:
   ```powershell
   C:\Users\Gin\miniconda3\condabin\conda.bat create -n property-watcher python=3.11 -y
   C:\Users\Gin\miniconda3\envs\property-watcher\python.exe -m pip install -r requirements.txt
   ```
2. Create the database and load the starting site/criteria:
   ```powershell
   python manage.py migrate
   python manage.py seed_data        # Hakim + Mandia + the v1 Villa Urquiza criteria
   ```
3. **Create your login (required for the admin and the in-app control panel,
   including the Matches page):**
   ```powershell
   python manage.py createsuperuser
   ```
   Choose your own username/password. Without this you cannot reach `/admin/` or
   any control-panel page. To change it later: `python manage.py changepassword
   <username>`.
4. *(Optional)* Set up email alerts: copy `.env.example` to `.env` and fill in a
   **Gmail App Password** (see section 7). `.env` is never committed.

---

## 2. Daily use after a reboot

**Start the app (no terminal needed):**
1. Double-click **`start_watcher.bat`** in the project folder.
2. A small console window opens; your browser opens to the **Matches** page once
   the server is ready.
3. Leave the console window open while you use the app.

**View matches:** the page that opens (http://127.0.0.1:8000/) lists active
listings that match your saved criteria, with a **View ↗** link to each original
listing. Badges: **NEW** (first seen last run), **RESERVED** (held but shown),
**up/down %** (price changed). Hover the dotted-underlined terms for help.
Click a listing's **address** to open its page: current price, cost per m²,
change since first seen, days on market, a **price-history chart** (hover or
tab through the points) with a table of every price change, and any matching
listing on another site (a duplicate flag).

**Triage:** above the table, switch between **Open** and **Dismissed**, pick a
sort (cost/m², price, newest, size) and tick **Hide seen**. The **✕** on a row
(or **Not interested** on the listing page) dismisses a listing: it leaves the
Open view but comes back automatically if its price **drops**. Use **↺** in the
Dismissed view to restore it by hand. The listing page has a private **notes**
box; a note's first words show under the address in the table.

**Since your last visit:** when you come back to Matches after a while (30+
minutes), a blue strip says what changed meanwhile, e.g. *"3 new · 2 price
drops"*, and those rows get a blue edge. **Show only these** narrows the table
to them. Dismissed listings are left out.

**Is it a good price?** Under each cost/m², **"−12% vs area"** compares the
listing with the median USD/m² of *all* active listings the watcher sees in the
same neighborhood (same operation and m² basis). **▼** in green = cheaper than
the area; **▲** = pricier. It appears only when at least 5 comparable listings
exist; hover it for the median and sample size. Sort by **Cheapest vs area** to
bring the best relative deals to the top.

**Which version is running:** the sidebar footer of the local app shows `v0.5.0 (commit)`; `python manage.py app_version` prints the same. The web viewer's footer shows `Viewer v0.5.0 (commit) · laptop v0.5.0 (commit)`: the first is what Vercel deployed (also at `/version.json`), the second is the version that last synced from your laptop (or the hosted runner). If they differ the footer says so: update the older one (`git pull` on the laptop, or redeploy Vercel).

**E-mail digest for the people you invited:** each person can turn on, in the viewer's **Account** page, one e-mail per
run with only the counts ("3 new matches, 1 price drop") and a link to the viewer. It is sent from your laptop with your
`PW_SMTP_*` settings (the same Gmail app password as your own e-mail alerts) and needs `PW_WEB_URL` (the address of the
viewer) to put the link in. Without SMTP nothing is sent. The **Matches** tab also shows how many matches are new since
your previous visit.

**The first time someone signs in:** a person with no searches sees a welcome (what the app does, that the list of sites is
shared and their own searches, matches and notes are private, and three steps) instead of an empty page, and a one-line
reminder on All listings. **Create my first search** opens a guided form: one-click examples, the neighborhoods that exist
in the data (with counts), price, size, rooms and property types (a minus excludes: `-Local`). It is saved as a normal search
and the page says that matches appear after the next sync. The welcome, the form and the Account page are in Spanish by
default with an English toggle in the header; the rest of the viewer is English for now (#189). *How Property Watcher works*
(Account page) shows the welcome again.

**All listings:** Matches only shows listings that satisfy one of your searches. **All listings**
(sidebar; `#/all` on the web) shows every active listing, matching or not, with its neighborhood,
price, cost/m², site and a *Matches* column. Filter by neighborhood, site or *Matches a search*.
Some sites publish no neighborhood (Antar, Bercovich, Daniel Cohen): those can never match a
neighborhood filter, so choose **(no neighborhood)** in the Neighborhood filter to review them
by hand. The table shows 50 rows at a time (choose 25, 50 or 100 in *Per page*; it is remembered) with
the page numbers and "Page x of N" underneath. On the web the database sends only the page you look
at, so it opens fast even with thousands of listings.

**Trying the integration version:** `run_integration.cmd` (kept out of git, so it survives branch switches;
if it is missing, ask for it again) unpacks `origin/integration` into `.integration/app` and runs it on
http://127.0.0.1:8000/ with its own database copy `db.integration.sqlite3` (made from your real one on first run;
`run_integration.cmd fresh` re-copies it, `run_integration.cmd real` uses the real database and applies migrations to it).
Stop the normal launcher first (same port).

**Control panel & theme:** the sidebar has **Matches · All listings · Criteria · Duplicates ·
Sites · Runs · Candidates · Settings · Admin · Shut down**, plus a **🌓 Theme** button (dark by
default; your choice is remembered). Every page, including Matches, asks you to
log in (the superuser from setup) the first time. The UI is responsive (narrow
windows get a card layout), but the server only listens on this computer
(127.0.0.1), so it isn't reachable from your phone or other devices.

**Run a scrape manually:** click **Run now** next to a site (or **Run all** at
the top) on the **Sites** page — no terminal needed. The crawl continues in a
background worker if you navigate away. See section 3a. Or from a terminal
(normally the scheduler does this — see section 8):
```powershell
C:\Users\Gin\miniconda3\condabin\conda.bat activate property-watcher
python manage.py run_watch
#   --site Hakim     only one site (name substring)
#   --no-fx          skip the ARS->USD rate fetch
#   --no-alerts      don't send notifications this run
```

**Check it's healthy:** Matches and Sites show **"Last checked N h ago"**
under the title, and turn it into a warning banner when no crawl has
succeeded within the staleness window (24 h by default) — usually a sign the
Task Scheduler job stopped. The **Runs** page lists every crawl (scheduled,
**Run now**, or terminal) with per-site results; expand a row's *Sites* cell
for details. From a terminal:
```powershell
python manage.py status
```
Shows each site's enabled/paused state, last run, last success, listing counts,
and the current match count. (See section 9 to interpret it.)

**Stop the app:** click **Shut down** in the top-right of any page → confirm.
You'll see "safe to close this tab". Or just close the launcher console window.

---

## 3. Adding a site

**Automatic (recommended).** Put the agency in `batch_candidates.yaml` (name, url) and run:
```powershell
python manage.py add_sites_batch --config batch_candidates.yaml --auto-approve
```
Each site is crawled once and checked against objective quality gates: complete
enumeration, plausible prices and currency, links on the site's own host, and a
neighborhood or address on most listings. A site that passes is **enabled
automatically**; a site built from a config (not a dedicated Tokko/Pixel/Xintel adapter)
starts on **probation**: its first 3 runs are re-checked before anything is saved (a
failure pauses it and you get the usual health alert), and alerts for its matches are
held until probation ends. A site that fails stays out and the reasons are printed.
Sites saved disabled by an older version: `python manage.py activate_sites`.

When onboarding uses a platform preset, a reviewed per-site seed, or a
synthesized config, the selected spec and its origin are saved with the Site
in the local database. Later crawls use that saved `SiteConfig`; the
hand-authored per-host entries are onboarding seeds, not the runtime config.

**Manual steps** (if you want to look first):

1. **Dry-run** (looks only, writes nothing) — confirm it parses correctly:
   ```powershell
   python manage.py add_site https://www.example.com.ar/
   ```
   It prints the detected platform, how many listings it enumerated, and a sample
   of parsed fields with source links. Open a couple of links and check the parsed
   price/type/neighborhood look right.
2. **Save it** (created **disabled** so nothing runs until you've reviewed it):
   ```powershell
   python manage.py add_site https://www.example.com.ar/ --save
   ```
3. **Enable it**: open the **Sites** page (top nav) and click **Enable** on that
   site (or Admin → Sites → tick Enabled).
4. (Recommended) confirm you're comfortable scraping it / have any needed consent
   before letting the scheduler hit it repeatedly.

> If `add_site` reports it couldn't build a config (an unusual custom site), the
> output tells you what's missing. That's the onboarding "ladder" — most
> Argentine agency sites are Tokko, Pixel, or WordPress/RealHomes and work
> automatically.

### 3a. Running a scrape from the Sites page (no terminal needed)

Open the **Sites** page (top nav). Each row has a **Run now** button (crawls just
that site); there's also a **Run all** button at the top (crawls every enabled
site). The page queues the request and returns immediately; the local worker
continues if you navigate away or close the browser. Check **Runs** for the
persisted outcome and `run_watch.log` for worker diagnostics.

The worker is a separate Python process (detached on Windows and started in a
new session on POSIX). If the app or worker stops, the next visit to **Sites**
reconciles the saved request with its worker and run record; a dead worker is
reported as failed, and a request left before worker startup is retried.

- Starting a run reports that it was queued; this is not a success report. A
  worker error is saved to the run history and log. Refresh **Sites** to see
  whether a run is active before starting another.
- If a run is already in progress, both buttons show "A run is already in
  progress" instead of starting a second one on top of it.
- **This is for on-demand manual checks only.** Automatic periodic runs still
  happen via `scheduled_run.bat` + Windows Task Scheduler (section 8) — the
  buttons don't replace that, they're just a convenience for checking right now.

### 3b. The shared candidate list (`sync_agencies`)

A separate **public** repo (`crumpled_paper_thrower`) holds a plain list of
agency homepage URLs you've noted — `agencies.txt`, nothing else (no scraped
data, no evaluation). It's just a roster so "have we seen this agency?" is
answerable from any conversation.

```powershell
python manage.py sync_agencies              # list new URLs (in the public list, not yet in your DB)
                                            #   and dry-run each (platform, count) — writes nothing
python manage.py sync_agencies --auto-approve   # + add/enable ones that pass the add_site quality gates
python manage.py sync_agencies --push-new       # propose your DB-only sites back to the public list (opens a PR)
```

Without `--auto-approve` it only *shows* candidates for you to review — you still
choose which to `add_site --save`. The public list's bar is low ("is an agency
homepage"), so expect some entries to be unusable; that's why nothing is
auto-added by default.

**The scheduled `cycle` works through this list by itself** (Issue #423): after each
run it checks up to 5 agencies (15 minutes at most), new ones first, then old
rejections worth another look. A site that passes the quality gates and has
listings in the barrios of your searches is enabled on probation and crawled from
the next run. What you rejected, and sites that refuse automated access, are left
alone. Turn it off with `PW_ROSTER_SWEEP_PER_CYCLE=0` in `.env`; see what is due with
`python manage.py sync_roster --sweep --dry-run`. Details: `docs/roster-sweeps.md`.

---

## 4. Editing your search criteria

You can keep **several saved searches** (e.g. "Villa Urquiza up to USD 80k" and
"Coghlan 2+ rooms"). A listing is a match when it fits **any** enabled one. On
the **Criteria** page, pick a search from the tabs to edit it; **＋ New search**
and **Duplicate** create one that starts **disabled** (tick *Enabled* when it's
ready), and **Delete this search** removes it. On **Matches**, the *Search*
selector narrows the table to one search, and a 🔎 tag under a listing says
which search it matched when it doesn't match all of them.

**From the web viewer too.** The web viewer has a **Searches** page with the same
fields (edit, add, delete). Changes made there are applied by your laptop on its
next sync, which also recomputes the matches; if you edit the same search in both
places, the later edit wins.

Open the **Criteria** page in the top nav (in-app, no admin needed) — or
Admin → **Search criteria**. On save you get a message listing exactly what
changed (e.g. "Price max: 80000 → 90000"). Fields, in plain language:

| Field | Meaning |
|-------|---------|
| **Enabled** | Untick to ignore this criteria set. |
| **Neighborhoods** | List of canonical names, e.g. `["Villa Urquiza"]`. Must match the normalized name shown on the matches page. |
| **Operation type** | `sale` or `rent`. |
| **Price currency** | Comparison currency (USD). ARS listings are auto-converted. |
| **Price min / max** | USD bounds. The 45 000 floor also drops `$1`/placeholder listings. Leave max blank for "no upper limit". |
| **m2 min / max** | Floor-area bounds in m². |
| **Property types** | Empty = any; otherwise a list like `Departamento, PH`. A minus in front **excludes** a word: `-Local, -Fondo de comercio` keeps every type except those (whole words, any case or accent: `-local` also drops "Local comercial", not "Localidad"). You can mix both: `Departamento, -Local`. |
| **Rooms min / max** | Optional room-count bounds. |

Changes take effect on the next page load / next `run_watch` — no restart needed.

**To preview the effect without changing the saved criteria**, use the read-only
validator (great for sanity-checking):
```powershell
python manage.py validate_matches --neighborhood "Villa Urquiza" --no-max-price
#   also: --price-min / --price-max / --no-min-price / --m2-min / --m2-max / --operation
```
It prints what matches, with links, plus a tally of how many listings each rule
excluded. It never edits your stored criteria.

---

## 5. Reviewing duplicate flags (same property on two sites)

When the same property appears on two different agencies, the tool raises a
**pending duplicate flag** for you to judge (it never auto-merges).

1. Open the **Duplicates** page in the top nav — pending flags show both listings
   side by side with their source links (or use Admin → Duplicate flags).
2. Open both source links to compare.
3. Click **Confirm duplicate** (same property on both sites) or **Not a
   duplicate** (coincidental similarity). The flag then drops off the list.

(With only the three current sites, flags are rare — they appear when coverage
overlaps.)

---

## 6. Alerts — what fires and when

After each `run_watch`, you get a **private** notification (to you only) when
something actionable happens — never for "nothing changed":

- a **new** listing matches your criteria,
- a **price drop** on a listing you're already matching,
- a **reserved → active** reopening (an opportunity coming back),
- a pending **duplicate** to review.

A run sends **one** notification, however much it found, and it only gives the counts
(e.g. "311 new matches, 2 price drops") with a button to open the app: the listings
are on the Matches page, not in the pop-up.

Each event alerts **once** (a second, different price drop alerts again; the same
one doesn't). Normal quiet operation = nothing matched, which is expected when
stock sits above your band.

---

## 7. Alert delivery: toast vs. email

Set the backend in `.env` (copy from `.env.example`):

- **`PW_NOTIFIER=toast`** (default): a Windows desktop pop-up. Best when you're at
  the machine.
- **`PW_NOTIFIER=email`**: emails a summary to yourself. **Use this for scheduled
  runs**, since toasts need you to be logged in.
  1. Create a Gmail **App Password**: https://myaccount.google.com/apppasswords
  2. In `.env` set `PW_NOTIFIER=email`, `PW_SMTP_USER`, `PW_SMTP_PASSWORD` (the app
     password), `PW_ALERT_TO`.

**Heartbeat** (proof of life): with `PW_HEARTBEAT=1`, the `heartbeat` command sends
a positive "still alive, N listings tracked, K matches" digest. Schedule it (e.g.
weekly) so that, even with no matches, you get periodic confirmation it's running:
```powershell
python manage.py heartbeat        # honors PW_HEARTBEAT; add --force to send regardless
```

---

## 8. Automatic scraping (Windows Task Scheduler)

> Shared-state cycles restore and save one private checkpoint in Supabase, so
> the laptop and GitHub Actions do not use divergent crawler databases. A
> renewable lease prevents overlapping cycles. Choose one routine schedule
> (laptop Task Scheduler or GitHub Actions) to avoid redundant crawls; the
> other runner can still be used on demand. Initialize the checkpoint and set
> up the hosted environment as described in `docs/SETUP_CLOUD.md`.

So scrapes can run on the laptop schedule or the hosted GitHub Actions schedule:

1. Open **Task Scheduler → Create Task**.
2. **General**: name it "Property Watcher".
3. **Triggers**: Daily, repeat every 8 hours (gentle; there's no urgency).
4. **Actions**: Start a program → point it at **`scheduled_run.bat`** in the
   project folder (it activates the env and logs to `run_watch.log`). It runs
   `manage.py cycle --shared-state`: restore the private checkpoint, pull
   web-viewer triage, process "Add a site" requests, crawl, push results, and
   save the new checkpoint. Seed the checkpoint first; see `docs/SETUP_CLOUD.md`.
5. **Conditions**: start only if a network connection is available.
6. Click **Run** once to test, then check `run_watch.log`.

**"Run now" from the web viewer.** The web viewer has **Run now** in its
menu and on the **Sites** page (admins only). A browser cannot start anything on your laptop, so it leaves a
request and the laptop picks it up with a second, tiny task that checks every 5
minutes (one small HTTPS call when nothing is pending; it runs a full cycle only
when you asked). Create it once, in PowerShell from the project folder:

```powershell
$action   = New-ScheduledTaskAction -Execute "$PWD\scheduled_poll.bat" -WorkingDirectory "$PWD"
$trigger  = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5) `
              -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
              -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 4)
Register-ScheduledTask -TaskName "PropertyWatcher poll" -Action $action -Trigger $trigger -Settings $settings
```

Why those options: `-RepetitionDuration` keeps the 5-minute repetition from ending; the battery flags let it
run on a laptop that is unplugged (Task Scheduler's defaults skip it then); `-ExecutionTimeLimit` stops a hung
check after 4 hours, because with `IgnoreNew` a hung instance blocks every later one. If you registered the task
with the older snippet, run `Unregister-ScheduledTask -TaskName "PropertyWatcher poll" -Confirm:$false` first.
**No window every 5 minutes:** double-click **`toggle_poll_window.bat`** in the project folder (Windows asks for
administrator permission). It switches the poll task to run in the background ("whether the user is logged on or
not", as you, with no stored password) and says so; run it again to bring the window back
(`toggle_poll_window.bat -Mode hidden` or `-Mode visible` sets one explicitly). Only the poll task changes: the crawl
tasks keep their window so their Windows pop-up alerts still show.
Even when this task is down, a request is not lost: the next scheduled run does what it asks and closes it
("Covered by a scheduled run").

(or leave `python manage.py poll_run_requests --loop --every 60` running in a
console). The button's card shows when the laptop last checked in, so you can tell
whether it is on; a request just waits until it is back. Only one run can be open
at a time. Output goes to `poll.log`. The cycle it runs applies the filter edits
you made on the web, checks requested sites, crawls and publishes the results.

**Manually process a larger site-request queue.** From PowerShell in the
project folder, run:

```powershell
python manage.py cycle --shared-state --no-crawl --request-limit 20 --trigger manual
```

This pulls viewer decisions, checks up to 20 pending site requests in sequence,
and pushes the results without crawling sites that are already enabled. Each
request still goes through the normal URL safety and robots.txt checks, uses
one Fetcher for the batch, respects the minimum request delay, and passes the
existing quality checks. The limit defaults to 5 and cannot exceed 20; repeat
the command to process the next batch. Cloud credentials must be configured on
this laptop for the request queue to be available. With shared state enabled,
keep `--shared-state` on every cycle so local and hosted runs use the same DB.

**Only one crawl at a time.** Every crawl (scheduled `cycle`, **Run now**,
**Check for new agencies**, **Approve**, or `run_watch` in a terminal) takes a
lock file, `crawl.lock`, so the "≥5 s between requests across all sites" rule
holds even across processes. In the app, a click while another crawl runs shows
"A crawl is already in progress". A **scheduled** run that finds the lock taken
*waits up to 15 minutes* for it, then *skips* the site requests and crawl for
that cycle (logged in `run_watch.log`; the web-triage pull/push still run and the
next interval catches up). A terminal run fails fast with exit code 75. If a
crawl crashed and left `crawl.lock` behind, it is taken over automatically once
its process is gone (or its heartbeat has been silent for 10 minutes; a crawl that is
still fetching is never taken over, however long it runs); you never need to delete it by hand.

For unattended runs set `PW_NOTIFIER=email` so you actually receive alerts.

> **Limit to understand:** if the PC is off or the task never fires, *nothing
> runs and nothing can alert you* — not even failure alerts. That's why the
> heartbeat matters: if you stop receiving the weekly heartbeat, investigate. You
> can also enable Task Scheduler's own "on failure" email/history as a backstop.

---

## 9. Troubleshooting

A one-hour wait makes enabled cycle steps eligible again. It never starts a cycle.
This includes backups, valuation, market estimates, FX history and UVA. The legacy
`*_EVERY_DAYS` settings keep disabled steps off at zero. Positive waits are capped at
one hour. The same limit applies to failed detail fetches, automatic site retries,
configuration repair attempts and candidate checks. Manual pauses, dismissed
proposals and robots restrictions still apply.

**Read `python manage.py status` first.** Each site shows `enabled`, `paused`,
`last_run`, `last_success`, and counts.

- **Something wrote bad data and you want yesterday's database back** — every `cycle` makes at most one copy per hour of
  `db.sqlite3` before it writes anything, into `backups\` in the project folder (7 recent + 4 weekly copies
  are kept; compressed; never committed). With no crawl running, in the project folder:
  ```powershell
  python manage.py backup_db --list
  python manage.py restore_db db-20261220-080000.sqlite3.gz --yes
  ```
  The current database is kept next to it as `db.sqlite3.before-restore-<time>`, so a restore can be undone.
  `python manage.py backup_db` makes a copy right now; `PW_BACKUP_DIR` moves the folder (OneDrive, for example)
  and `PW_BACKUP_EVERY_DAYS=0` turns the cycle backup off.
- **After a `git pull`** nothing else is needed: if the update changes the database, the next scheduled run makes
  a backup, applies the change and continues (a line `== migrate:` in `run_watch.log`). If something goes wrong it
  stops, and the message says how to restore that backup. To use the app before that run, or with
  `PW_AUTO_MIGRATE=0`, run `python manage.py migrate` yourself.
- **"Run now" waits forever; the card says the laptop synced recently but "the task that handles Run now has not
  checked in since …"** (or "checked in N days ago") — the **PropertyWatcher poll** task is not running, while
  the scheduled cycle still is. In PowerShell from the project folder:
  ```powershell
  Get-ScheduledTask -TaskName "PropertyWatcher poll" | Get-ScheduledTaskInfo | Select-Object LastRunTime, LastTaskResult, NextRunTime
  Get-ScheduledTask -TaskName "PropertyWatcher poll" | Select-Object State
  Get-Content .\poll.log -Tail 30
  ```
  Missing task, empty `NextRunTime` or `Disabled`: register it again with the snippet in section 8. `State`
  `Running` for hours or days: a check is hung and blocks the next ones; `Stop-ScheduledTask -TaskName
  "PropertyWatcher poll"`, then register it again (the new snippet stops a hung check after 4 hours). Then run
  `.\scheduled_poll.bat` once and read the last lines of `poll.log`: "no pending run request" or "request N
  done" means it works.

- **A site shows `paused=True`** — its layout probably changed and the scraper
  couldn't parse it (breakage detection paused it so it won't record garbage).
  The matches page also shows a red banner. Often it was a one-off bad response:
  every run retries a paused site on its own once 6 h have passed (on probation, so
  nothing is written unless it passes the quality checks), and it resumes by itself
  if the site parses again. The next run also tries to generate a
  replacement scraper config from the live site; if it finds most of the
  listings you already have, the banner shows what it found with **Apply and
  resume** / **Dismiss** (nothing changes until you choose). Otherwise check the
  site in a browser; the adapter/config may need a manual update. To retry once you
  believe it's fine: `python manage.py run_watch --site <name> --force-paused`.
  You'll also have received a "PAUSED" health alert, and a "RESUMED" one when it
  recovers.

- **A site paused with "N/N listings violate the normalized item contract"**: every
  card lacks a field the contract requires (Issue #297: Cavallari's cards carry no
  property type). The note's second coverage line ("all N parsed: coverage
  price/area/location/type=...") shows which field is missing. The first line only
  counts accepted listings, so it reads 0% everywhere when none pass. When the fix is a
  reviewed patch to the site's config (`SPEC_PATCHES` in `watcher/platforms/site_specs.py`),
  the next run proposes your stored config with the patch merged in (a repair is
  tried at most every 3 days per site). It dry-runs it and applies it only if the
  quality checks pass. The site then resumes on probation, and its
  history is kept. To review it: the run output shows `[<site>] repair: ...`, and
  `status` shows the site unpaused. To force it sooner:
  `python manage.py run_watch --site <name>`. Don't use `--force-paused` before the
  fix is merged: the same contract failure would pause it again.

- **A site is "degraded"** (a badge on Sites, a `DEGRADED` health alert, a line in
  `status`): its latest complete run read far fewer listings, or far fewer prices,
  surfaces, locations or types, than its own recent runs. Every per-run check still
  passed, so nothing was paused. Usually a selector stopped matching part of the
  cards, or the catalog lost a section. Open the site's health page (click its name
  on Sites) to see which number dropped and since when. Then compare a card on the
  site with the same listing in the app. It clears by itself (a `RECOVERED` alert)
  once a run is back to the site's usual numbers.

- **A site is "stale"** (no `last_success` for >24h) — it's been failing or
  disabled. You'll get a health alert on the transition. Check `last_run` vs
  `last_success`: if runs are happening but not succeeding, look at
  `run_watch.log`.

- **"FX rate unavailable" alert** — the blue/MEP rate source was unreachable; ARS
  listings are converting on a stale/last-known rate (USD listings are
  unaffected). It self-clears with a "restored" alert when the source returns.
  The stale rate is the newest stored day in the daily FX table (`FxDaily`).
  Each run stores that day's official, MEP and blue quotes there in one request.
  The scheduled `cycle` fills in the history by itself: the first time, then once a
  week for the days the laptop was off. That is 3 requests to a public API, and days
  already stored are kept. To fill it now: `python manage.py fx_backfill`
  (`--kinds blue`, `--since 2025-01-01`, `--dry-run`).

- **No matches ever** — usually correct: the cheapest Villa Urquiza sale stock is
  currently above the 80k cap. Confirm with
  `validate_matches --neighborhood "Villa Urquiza" --no-max-price`. The levers are
  adding agencies (section 3) or revising the band (section 4) — not loosening to
  manufacture results.

- **Launcher says "Something is already listening on 127.0.0.1:8000"** — the app
  is already running (open http://127.0.0.1:8000/) or another program uses that
  port. Shut down the existing one first.

- **Shut down button didn't stop it** — it only works when started via
  `start_watcher.bat` (single-process mode). If you ran `runserver` yourself,
  stop it with Ctrl+C in that terminal.

- **The DB got big** — bound observation history (keeps recent + a window,
  never the latest):
  ```powershell
  python manage.py prune_observations --dry-run   # preview
  python manage.py prune_observations             # apply
  ```

---

## 10. Setting up a new machine

This project runs on **native Windows on each machine** (not WSL2 — see the
note at the top of this manual and `docs/MULTI_DEVICE_WORKFLOW.md` §2). Each
machine gets its own local clone, its own named conda environment, and its
own local `db.sqlite3` — nothing is shared or synced automatically.

1. **Clone the repo:**
   ```powershell
   git clone https://github.com/King-Zalogon/property-listing-watcher.git
   ```
2. **Run `setup.bat`** (double-click it in the cloned folder). It auto-detects
   your Miniconda/Anaconda install (checks `%USERPROFILE%\miniconda3`,
   `%USERPROFILE%\anaconda3`, a couple of other common locations, then falls
   back to `conda info --base` if `conda` is on PATH), creates the
   `property-watcher` conda environment, installs dependencies from
   `requirements.txt`, runs migrations, and prompts you to create an admin
   login.
3. **Copy `.env.example` to `.env`** and fill in your own values (SMTP
   credentials if you want email alerts, etc.). `.env` is **not** committed —
   it's per-machine and must be created fresh on every machine; there is
   nothing to copy from the other machine.
4. **Adjust the conda path only if auto-detection failed.** Setup will tell
   you plainly if it couldn't find a conda install — in that case, open
   `_env_locate.bat` in the project root and set the
   `MINICONDA_BASE_OVERRIDE` line (near the top of the file) to your
   install's base directory, e.g.:
   ```bat
   set "MINICONDA_BASE_OVERRIDE=D:\tools\miniconda3"
   ```
   That's the **only** line that should ever need a manual edit — every other
   path in the `.bat` files is already relative to the project folder
   (`cd /d "%~dp0"`) and needs no changes regardless of where you clone the
   repo or what your Windows username is.
5. **Verify:**
   ```powershell
   python manage.py status
   python manage.py run_watch
   ```
   `status` should show your sites (seeded by `setup.bat`'s migrate step, or
   already present if you inherited a populated DB some other way);
   `run_watch` should complete without errors and report a listing count.
6. **Task Scheduler — read this before enabling it:** set up
   `scheduled_run.bat` under Windows Task Scheduler (section 8) **only if this
   is meant to be the scheduled machine**. Per section 8's warning: only ONE
   machine should ever have the schedule active. If the other machine already
   has it running, use this one for development and manual **Run now** checks
   only (Sites page, section 3a) — don't also enable the schedule here.

That's the whole list — there's no `environment.yml` to keep in sync and no
shared `$PROJECTS_DIR`; `requirements.txt` plus the auto-detecting `.bat`
files are the entire portability story for this project.
