"""Regenerate docs/screenshots/: a few small WebP captures of the web viewer with demo data.

    python scripts/docs-screenshots.py

Runs the same throwaway demo stack as `manage.py screenshot_ui --target web` (never real data), keeps the
dark theme of a handful of pages on desktop and mobile, crops very tall pages and re-encodes them as WebP
through Chromium so the repo stays small (a few hundred KB in total). /screenshots/ stays git-ignored.
"""
import base64
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from playwright.sync_api import sync_playwright  # noqa: E402

from watcher.devtools.screenshots import capture  # noqa: E402

OUT = ROOT / "docs" / "screenshots"
PAGES = ["matches", "listing", "sites", "searches", "market"]
VIEWPORTS = ["desktop", "mobile"]
MAX_HEIGHT = 1800   # a full-page capture of a long list is cropped here
QUALITY = 0.8

CONVERT = """async ([b64, maxHeight, quality]) => {
  const img = new Image();
  img.src = 'data:image/png;base64,' + b64;
  await img.decode();
  const canvas = document.createElement('canvas');
  canvas.width = img.width;
  canvas.height = Math.min(img.height, maxHeight);
  canvas.getContext('2d').drawImage(img, 0, 0);
  return canvas.toDataURL('image/webp', quality).split(',')[1];
}"""


def main():
    with tempfile.TemporaryDirectory() as tmp:
        shots_dir = Path(tmp) / "shots"
        shots = capture(ROOT, shots_dir, pages=PAGES, viewports=VIEWPORTS, themes=["dark"],
                        audit=False, target="web")
        OUT.mkdir(parents=True, exist_ok=True)
        for old in OUT.glob("*.webp"):
            old.unlink()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ.get("PW_CHROMIUM_EXECUTABLE") or None)
            try:
                page = browser.new_page()
                for shot in shots:
                    source = shots_dir / shot.path
                    data = page.evaluate(CONVERT, [base64.b64encode(source.read_bytes()).decode(),
                                                   MAX_HEIGHT, QUALITY])
                    name = f"{shot.page}--{shot.viewport}.webp"
                    (OUT / name).write_bytes(base64.b64decode(data))
                    print(f"{name}: {(OUT / name).stat().st_size // 1024} KB")
            finally:
                browser.close()


if __name__ == "__main__":
    main()
