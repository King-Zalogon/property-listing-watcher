#!/usr/bin/env bash
# Everything CI checks, in one command (run before pushing):
#   scripts/check.sh            # lint + tests + strict screenshots (local UI and web viewer)
#   scripts/check.sh --fast     # lint + tests only
set -euo pipefail
cd "$(dirname "$0")/.."
python -m ruff check .
for f in web/*.js web/*.mjs; do node --check "$f"; done
python manage.py makemigrations --check --dry-run
PW_REQUIRE_CLOUDSTACK=1 python -m pytest -q
if [ "${1:-}" != "--fast" ]; then
  python manage.py screenshot_ui --strict --scenarios demo empty --viewports desktop tablet mobile
  python manage.py screenshot_ui --strict --target web --out screenshots/web-viewer \
    --scenarios demo empty --viewports desktop tablet mobile
fi
echo "All checks passed."
