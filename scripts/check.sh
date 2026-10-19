#!/usr/bin/env bash
# Everything CI checks, in one command (run before pushing):
#   scripts/check.sh            # lint + tests + strict screenshots (local UI and web viewer)
#   scripts/check.sh --fast     # lint + tests only
set -euo pipefail
cd "$(dirname "$0")/.."
python -m ruff check .
python -m mypy
npm run check
python manage.py makemigrations --check --dry-run
echo "Random test order seed: ${PW_TEST_ORDER_SEED:-22101} (global)"
PW_REQUIRE_CLOUDSTACK=1 python -m pytest -q --random-order --random-order-bucket=global \
  --random-order-seed="${PW_TEST_ORDER_SEED:-22101}"
if [ "${1:-}" != "--fast" ]; then
  python scripts/web-performance.py
  python manage.py screenshot_ui --strict --scenarios demo empty --viewports desktop tablet mobile
  python manage.py screenshot_ui --strict --target web --out screenshots/web-viewer \
    --scenarios demo empty --viewports desktop tablet mobile
fi
echo "All checks passed."
