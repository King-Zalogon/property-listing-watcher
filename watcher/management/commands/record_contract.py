"""Record a golden contract for a site from its stored snapshot (Issue #250).

    python manage.py record_contract "Site" --name site_venta [--kind good]

The pages of the site's snapshot (scrubbed, local) and what its adapter makes of them are written under
``watcher/tests/contracts/<name>/``. Review the diff and commit it: from then on ``check_contracts`` and the test
suite fail, naming the listing and field, whenever the parse changes.
"""
from django.core.management.base import BaseCommand, CommandError

from watcher import contracts
from watcher.fetch import snapshots
from watcher.models import Site


class Command(BaseCommand):
    help = "Write a golden contract (pages + expected parse) for a site from its last good/failed snapshot."

    def add_arguments(self, parser):
        parser.add_argument("site", help="Site name or id.")
        parser.add_argument("--name", required=True, help="Contract folder name, e.g. mandia_venta.")
        parser.add_argument("--kind", choices=snapshots.KINDS, default="good")

    def handle(self, *args, **opts):
        ref = opts["site"]
        site = Site.objects.filter(name=ref).first() or (Site.objects.filter(pk=ref).first() if ref.isdigit() else None)
        if site is None:
            raise CommandError(f"No site named or numbered {ref!r}.")
        snap = snapshots.load(site, opts["kind"])
        if snap is None:
            raise CommandError(f"{site.name} has no {opts['kind']} snapshot yet.")
        config = getattr(site, "config", None)
        info = {"name": site.name, "base_url": site.base_url, "platform": site.platform,
                "site_config": site.site_config}
        try:
            folder = contracts.record(opts["name"], info, config.spec if config else None, snap.pages)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        document = (folder / "contract.json").read_text(encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"Contract written to {folder}"))
        self.stdout.write(f"{len(snap.pages)} page(s); review contract.json, then commit the folder. "
                          f"({len(document)} bytes)")
