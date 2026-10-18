"""Canary crawl: one catalog page per site, to catch a redesign between full runs (Issue #250).

    python manage.py canary [--site NAME] [--no-alerts]

Schedule it every few hours (see docs/DRIFT.md); it takes the crawl lock like any crawl and skips when one is running.
"""
from django.core.management.base import BaseCommand

from watcher.fetch.fetcher import build_fetcher
from watcher.services import crawl_lock, preflight
from watcher.services.canary import run_canary
from watcher.services.health_alerts import run_drift_alerts


class Command(BaseCommand):
    help = "Read the first catalog page of each enabled site and compare its structure with the usual one."

    def add_arguments(self, parser):
        parser.add_argument("--site", help="Limit to sites whose name contains this text.")
        parser.add_argument("--no-alerts", action="store_true", help="Record the shapes but send no alert.")

    def handle(self, *args, **opts):
        preflight.require_migrated()
        try:
            with crawl_lock.hold("canary", wait=60):
                fetcher = build_fetcher()
                try:
                    results = run_canary(fetcher, only=opts["site"])
                finally:
                    fetcher.close()
        except crawl_lock.CrawlBusy as exc:
            self.stdout.write(self.style.WARNING(f"{exc} Skipping this canary."))
            return
        for r in results:
            if r.note:
                self.stdout.write(self.style.WARNING(f"[{r.site.name}] {r.note}"))
            else:
                label = "STRUCTURE CHANGED" if r.flagged else "ok"
                self.stdout.write(f"[{r.site.name}] {r.similarity:.0%} like usual: {label}")
        flagged = sum(1 for r in results if r.flagged)
        self.stdout.write(f"{len(results)} site(s) checked, {flagged} flagged.")
        if not opts["no_alerts"]:
            sent = run_drift_alerts()
            self.stdout.write(f"drift alerts: {sent} change(s)" if sent else "drift alerts: no change")
