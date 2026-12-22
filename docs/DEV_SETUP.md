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

## Viewer checks (#226)

Use Node.js 22.16 or newer. Run `npm ci` once after updating the checkout; then
`npm run check` runs ESLint, Prettier, checkJs, Node tests and shipped resource
budgets. Both full check scripts invoke it. `python scripts/web-performance.py`
runs mobile Lighthouse against the local demo emulator (95 performance / 95
accessibility minimum); the full merge gate includes it. No production login,
remote agency or Supabase account is used. Generated reports stay under ignored
`.reports/`. On Windows the setup script provides Chromium; otherwise set
`PW_CHROMIUM_EXECUTABLE` to an installed Chromium binary.

### Diagnosing contention on Linux (#416)

On a three-vCPU Cloud guest without a GPU, compare the long tasks in
`.reports/lighthouse-trace.json` with the thread CPU time. Large gaps between
`dur` and `tdur` can indicate scheduling delays. On the guest with CPUs 0–2
and Debian Chromium Headless Shell 156, the following arrangement reserves
CPUs 0–1 for renderers and keeps the browser host and emulator on CPU 2.
Use only when those CPUs are available (`taskset -pc $$`). Set
`CHROME_SHELL` to the absolute path of the installed headless shell.

```sh
export CHROME_SHELL
export PW_CHROMIUM_EXECUTABLE="$(mktemp)"
cat > "$PW_CHROMIUM_EXECUTABLE" <<'SH'
#!/bin/sh
exec taskset -c 2 "$CHROME_SHELL" --disable-gpu --renderer-cmd-prefix="taskset -c 0,1" "$@"
SH
chmod +x "$PW_CHROMIUM_EXECUTABLE"
taskset -c 2 python scripts/web-performance.py
taskset -c 2 scripts/check.sh
```

Individual audits help diagnose variance. Keep the mobile profile and the
95/95 minimum on every route in the full local check.
