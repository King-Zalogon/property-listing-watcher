"""Verify the golden contracts offline (Issue #250). Exit status 1 when any contract no longer holds."""
from django.core.management.base import BaseCommand, CommandError

from watcher import contracts


class Command(BaseCommand):
    help = "Replay each golden contract's pages through its adapter and report what differs (no network)."

    def add_arguments(self, parser):
        parser.add_argument("names", nargs="*", help="Contract names (default: all).")

    def handle(self, *args, **opts):
        folders = contracts.contract_folders(set(opts["names"]))
        if not folders:
            raise CommandError("No contracts found.")
        failed = 0
        for folder in folders:
            problems = contracts.verify(folder)
            if not problems:
                self.stdout.write(self.style.SUCCESS(f"OK   {folder.name}"))
                continue
            failed += 1
            self.stdout.write(self.style.ERROR(f"FAIL {folder.name}: {len(problems)} difference(s)"))
            for problem in problems[:10]:
                self.stdout.write(f"       {problem}")
            if len(problems) > 10:
                self.stdout.write(f"       ... and {len(problems) - 10} more")
        if failed:
            raise CommandError(f"{failed} contract(s) no longer hold.")
