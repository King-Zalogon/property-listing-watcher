#!/bin/bash
# Claude Code on the web: install deps so tests and `manage.py screenshot_ui`
# work out of the box. No-op on local machines (conda env is set up by hand).
#
# No `set -e`: each step runs even if an earlier one failed (a failed pip install
# used to skip PostgREST and the Chromium export silently). Failures are reported
# on stderr and make the hook exit non-zero at the end.
set -uo pipefail
[ "${CLAUDE_CODE_REMOTE:-}" = "true" ] || exit 0
cd "$CLAUDE_PROJECT_DIR" || exit 1

failed=0
fail() { echo "session-start: $* FAILED" >&2; failed=1; }

# --ignore-installed packaging: the container's Debian `packaging` has no pip
# RECORD file, so pip can't uninstall it to upgrade (and aborts). Installing over
# it is fine; a venv would need PATH plumbing the docs and CI don't assume.
pip install -q --ignore-installed packaging -r requirements-dev.lock \
  || fail "pip install -r requirements-dev.lock"

# Locked development-only web checks (#226); production remains a static no-build app.
npm ci --no-audit --no-fund || fail "npm ci"

# PostgREST for the local Supabase emulator (cloud tests, web viewer dev).
scripts/get-postgrest.sh >/dev/null || fail "scripts/get-postgrest.sh"
[ -x .tools/postgrest ] || fail ".tools/postgrest missing (emulator tests will skip or fail)"

# Cloud containers ship a Chromium under /opt/pw-browsers; point Playwright at
# it instead of downloading one (its bundled build may not match).
chromium="${PLAYWRIGHT_BROWSERS_PATH:-/opt/pw-browsers}/chromium"
if [ -x "$chromium" ] && [ -n "${CLAUDE_ENV_FILE:-}" ]; then
  echo "export PW_CHROMIUM_EXECUTABLE=$chromium" >> "$CLAUDE_ENV_FILE" \
    || fail "exporting PW_CHROMIUM_EXECUTABLE"
else
  fail "PW_CHROMIUM_EXECUTABLE not set ($chromium not executable, or CLAUDE_ENV_FILE unset)"
fi

exit "$failed"
