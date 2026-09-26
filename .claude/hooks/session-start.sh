#!/bin/bash
# Claude Code on the web: install deps so tests and `manage.py screenshot_ui`
# work out of the box. No-op on local machines (conda env is set up by hand).
set -euo pipefail
[ "${CLAUDE_CODE_REMOTE:-}" = "true" ] || exit 0
cd "$CLAUDE_PROJECT_DIR"

pip install -q -r requirements-dev.lock
# PostgREST for the local Supabase emulator (cloud tests, web viewer dev).
scripts/get-postgrest.sh >/dev/null || true

# Cloud containers ship a Chromium under /opt/pw-browsers; point Playwright at
# it instead of downloading one (its bundled build may not match).
if [ -x /opt/pw-browsers/chromium ] && [ -n "${CLAUDE_ENV_FILE:-}" ]; then
  echo "export PW_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium" >> "$CLAUDE_ENV_FILE"
fi
