"""Run authenticated Lighthouse against a throwaway demo emulator, never real data."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from watcher.devtools.cloudstack import DemoCloud  # noqa: E402

with DemoCloud() as cloud:
    subprocess.run(["node", "scripts/web-lighthouse.mjs", cloud.url + "/"], cwd=ROOT, check=True)
