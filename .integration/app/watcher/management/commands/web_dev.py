"""Run the web viewer locally against the Supabase emulator, with demo data.

    python manage.py web_dev            # http://127.0.0.1:8787  (demo@example.com / demo-pass)
    python manage.py web_dev --empty    # empty-state data

Real Postgres + PostgREST + fake auth (watcher/devtools/cloudstack.py), filled
through the real cloud_sync push. Never touches your db.sqlite3 or Supabase.
"""
import time

from django.core.management.base import BaseCommand, CommandError

from watcher.devtools.cloudstack import DEMO_VIEWER, DemoCloud, available


class Command(BaseCommand):
    help = "Serve the web viewer against a local Supabase emulator with demo data."

    def add_arguments(self, parser):
        parser.add_argument("--port", type=int, default=8787)
        parser.add_argument("--empty", action="store_true")

    def handle(self, *args, **opts):
        ok, why = available()
        if not ok:
            raise CommandError(f"Emulator unavailable: {why}")
        with DemoCloud(empty=opts["empty"], port=opts["port"]) as sb:
            self.stdout.write(self.style.SUCCESS(
                f"Web viewer: {sb.url}   sign in as {DEMO_VIEWER[0]} / {DEMO_VIEWER[1]}   (Ctrl+C stops)"))
            try:
                while True:
                    time.sleep(3600)
            except KeyboardInterrupt:
                pass
