"""Queue unevaluated roster candidates as "needs review" (offline, no crawl).

    python manage.py queue_candidates                       # batch_candidates.yaml, up to 10 new
    python manage.py queue_candidates --limit 25
    python manage.py queue_candidates --roster-file agencies.txt
    python manage.py queue_candidates --dry-run             # list what would be queued

Reads local files only. Never fetches a site, never creates a Site: a human
approves or rejects each candidate on the Candidates page or the web viewer.
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from watcher.services import roster_queue


class Command(BaseCommand):
    help = "Queue new candidates from batch_candidates.yaml / a roster file as needs-review (no crawl)."

    def add_arguments(self, parser):
        parser.add_argument("--config", default=None,
                            help="batch_candidates.yaml-style file (default: the repo's batch_candidates.yaml).")
        parser.add_argument("--roster-file", default=None, help="Also read a local agencies.txt-style file.")
        parser.add_argument("--limit", type=int, default=roster_queue.DEFAULT_LIMIT,
                            help=f"Max candidates queued per run (1-{roster_queue.MAX_LIMIT}).")
        parser.add_argument("--dry-run", action="store_true", help="Report only; write nothing.")

    def handle(self, *args, **opts):
        config = Path(opts["config"] or Path(settings.BASE_DIR) / "batch_candidates.yaml")
        try:
            urls = roster_queue.read_batch_urls(config) if config.exists() else []
            if opts["roster_file"]:
                urls += roster_queue.read_roster_file(opts["roster_file"])
            if opts["dry_run"]:
                from django.db import transaction
                with transaction.atomic():
                    res = roster_queue.queue_candidates(urls, limit=opts["limit"])
                    transaction.set_rollback(True)
            else:
                res = roster_queue.queue_candidates(urls, limit=opts["limit"])
        except (ValueError, OSError) as exc:
            raise CommandError(str(exc)) from exc
        verb = "WOULD QUEUE" if opts["dry_run"] else "QUEUED"
        for url in res["queued"]:
            self.stdout.write(f"{verb} {url}")
        self.stdout.write(f"SUMMARY queued={len(res['queued'])} already_known={res['skipped_known']} "
                          f"deferred={res['deferred']}")
