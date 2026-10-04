---
name: ui-review
description: Screenshot the Property Watcher web UI with demo data and review it against the project's design standards. Use when changing templates/CSS, when asked to review, polish or check the UI, or to verify a UI change visually before committing.
---

# UI review loop

1. **Capture** (throwaway DB + demo data; the real `db.sqlite3` is never touched):
   ```bash
   python manage.py screenshot_ui --scenarios demo empty --viewports desktop tablet mobile
   ```
   Faster while iterating: `--pages matches sites --viewports mobile --themes light`.
   The **web viewer** (`web/`) is captured with `--target web` (runs on the local
   Supabase emulator; needs `scripts/get-postgrest.sh` + a Postgres server).
   Output for it lands under `screenshots/web/...`.
   Output: `screenshots/<scenario>/<page>--<viewport>--<theme>.png` + `screenshots/report.md`.
   If Playwright is missing: `pip install -r requirements-dev.txt && python -m playwright install chromium`.

2. **Read `screenshots/report.md`.** Automated findings (horizontal overflow,
   desktop tables that scroll sideways, WCAG AA contrast, unlabeled controls,
   nameless buttons/links, mobile tap targets < 24px, console/HTTP errors) are
   bugs: fix all of them. Stock Django admin pages (`login`, `admin`) are captured
   but not audited.

3. **Look at the images** with the Read tool — the automated checks miss
   layout and hierarchy problems. At minimum view `matches`, `sites`,
   `candidates` at desktop + mobile, in both themes. Check against
   `docs/WEB_APP_DESIGN_STANDARDS.md`: truncated/cut-off text, awkward wrapping,
   misaligned numbers, inconsistent number formatting, empty states that
   explain what to do next, visual hierarchy of primary actions, dark/light
   parity.

4. **Fix, then re-run step 1** until the report shows 0 findings and the images
   look right.

5. **Check the blast radius** of CSS/template changes with a before/after diff.
   Capture a baseline *before* editing (or from `main` via `git stash`), then:
   ```bash
   python manage.py screenshot_ui --out /tmp/shots-before        # before the change
   python manage.py screenshot_ui --compare /tmp/shots-before     # after the change
   ```
   `report.md` gains a "Visual changes vs baseline" list with % of pixels changed
   and a diff image per page (`screenshots/diff/...`, changes in magenta). Every
   changed page should be one you meant to change; look at the diffs of the rest. Run `python -m pytest -q` before committing — some tests assert
   rendered markup.

Notes
- Demo data lives in `watcher/devtools/demo_data.py`; extend it when a new UI
  state needs to be visible (keep it deterministic).
- Page list / viewports / audit JS: `watcher/devtools/screenshots.py`.
- CI runs the same capture with `--strict` and uploads the images as the
  `ui-screenshots` artifact on every PR.
