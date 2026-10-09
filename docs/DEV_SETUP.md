# Developer setup (native Windows)

Issue #219. CI runs the whole suite (lint, tests, Postgres emulator, Playwright, strict screenshots).
This page gets the **same** run working on a Windows machine, so a PR is checked before it is pushed.

## One-time setup

```powershell
.\.venv\Scripts\Activate.ps1          # the project's own environment (README "Setup")
pip install -r requirements-dev.lock
powershell -ExecutionPolicy Bypass -File scripts\setup-local-stack.ps1
```

`setup-local-stack.ps1` downloads portable PostgreSQL (EnterpriseDB zip, ~320 MB) and PostgREST
into `.tools\` (git-ignored) and installs Playwright's Chromium. Nothing is installed system-wide;
delete `.tools\` to undo. Re-running skips what is already there. Override versions with
`$env:PG_VERSION` / `$env:POSTGREST_VERSION`.

Check it: `python -c "from watcher.devtools import cloudstack; print(cloudstack.available())"`
should print `(True, '')`.

## Before every push

```powershell
scripts\check.ps1          # lint, node --check, migrations check, full pytest, strict screenshots
scripts\check.ps1 -Fast    # skip the screenshots
```

It mirrors `scripts/check.sh` step for step and sets `PW_REQUIRE_CLOUDSTACK=1`, so a missing emulator
fails instead of silently skipping tests. Paste the result in the PR's "Local verification" section.

## How the emulator finds its binaries

`watcher/devtools/cloudstack.py` looks, in order, at `PG_BIN`, `.tools\pgsql\bin`,
`/usr/lib/postgresql/*/bin`, then `PATH`; PostgREST at `POSTGREST_BIN`, `PATH`, then `.tools\postgrest[.exe]`.
Linux/CI behaviour is unchanged.
