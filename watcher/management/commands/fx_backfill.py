"""Fill the daily FX table with history (Issue #244): official, MEP and blue from ArgentinaDatos.

One GET per kind (each returns the whole series), honest User-Agent. Live: run it on the laptop.
Days already stored are never overwritten (a run's own quote of the day wins), so it can be re-run.
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from watcher.models import FxDaily
from watcher.services.currency import fetch_history


class Command(BaseCommand):
    stealth_options = ("get_json",)   # tests pass a fake fetcher; nothing leaves the machine
    help = "Fill FxDaily with the official/MEP/blue history from ArgentinaDatos (live; idempotent)."

    def add_arguments(self, parser):
        parser.add_argument("--kinds", default="oficial,mep,blue",
                            help="Comma-separated kinds (oficial, mep, blue). Default: all three.")
        parser.add_argument("--since", help="Only days on or after this date (YYYY-MM-DD).")
        parser.add_argument("--dry-run", action="store_true", help="Count what would be added; write nothing.")

    def handle(self, *args, kinds, since, dry_run, get_json=None, **options):
        wanted = [k.strip() for k in kinds.split(",") if k.strip()]
        unknown = sorted(set(wanted) - set(FxDaily.Kind.values))
        if unknown:
            raise CommandError(f"unknown kind(s): {', '.join(unknown)} (use {', '.join(FxDaily.Kind.values)})")
        try:
            start = date.fromisoformat(since) if since else None
        except ValueError as exc:
            raise CommandError(f"--since: {exc}") from exc
        for kind in wanted:
            series = [row for row in fetch_history(kind, get_json=get_json) if start is None or row[0] >= start]
            have = set(FxDaily.objects.filter(kind=kind).values_list("date", flat=True))
            new = [FxDaily(date=day, kind=kind, buy=buy, sell=sell, source="argentinadatos")
                   for day, buy, sell in series if day not in have]
            if not dry_run:
                FxDaily.objects.bulk_create(new, ignore_conflicts=True)
            span = f"{series[0][0]}..{series[-1][0]}" if series else "no data"
            verb = "would add" if dry_run else "added"
            self.stdout.write(f"{kind}: {len(series)} day(s) ({span}); {verb} {len(new)}, "
                              f"kept {len(series) - len(new)} already stored")
