"""Re-run a site's adapter on its stored raw pages, offline (Issue #223).

    python manage.py replay_snapshot "Site name" --kind failed
    python manage.py replay_snapshot "Site name" --kind failed --to-fixtures cavallari_broken

Reads the scrubbed snapshot the crawler kept (``fetch/snapshots.py``), answers every request of the adapter from it
and reports what the adapter makes of it: listings, completeness, anomaly, and the quality verdict. Nothing is fetched
and nothing is written to the database; with ``--to-fixtures`` the pages become test fixtures to keep.
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from watcher.fetch import snapshots
from watcher.models import Site
from watcher.services.ingest import build_adapter
from watcher.services.run_quality import assess

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"


class Command(BaseCommand):
    help = "Replay a site's last good/failed raw snapshot through its adapter, offline."

    def add_arguments(self, parser):
        parser.add_argument("site", help="Site name or id.")
        parser.add_argument("--kind", choices=snapshots.KINDS, default="failed")
        parser.add_argument("--to-fixtures", metavar="SLUG", help="Also write the pages as fixtures named SLUG_pN.* "
                            "(+ SLUG.manifest.json) in watcher/tests/fixtures.")

    def handle(self, *args, **opts):
        ref = opts["site"]
        site = Site.objects.filter(name=ref).first() or (Site.objects.filter(pk=ref).first() if ref.isdigit() else None)
        if site is None:
            raise CommandError(f"No site named or numbered {ref!r}.")
        snap = snapshots.load(site, opts["kind"])
        if snap is None:
            raise CommandError(f"{site.name} has no {opts['kind']} snapshot yet.")
        client = snapshots.SnapshotClient.from_snapshot(snap)
        result = build_adapter(site, client).crawl()
        cfg = settings.WATCHER
        quality = assess(result.listings, complete=result.complete,
                         max_invalid_rate=cfg["QUALITY_MAX_INVALID_RATE"],
                         max_duplicate_rate=cfg["QUALITY_MAX_DUPLICATE_RATE"])
        self.stdout.write(f"{site.name}: {opts['kind']} snapshot of {len(snap.pages)} page(s), "
                          f"kept at {_when(snap.at)}; note then: {snap.meta.get('note') or '-'}")
        self.stdout.write(f"replay: {len(result.listings)} listing(s), complete={result.complete}, "
                          f"anomaly={bool(result.anomaly)}, quality={quality.verdict}"
                          + (f" ({'; '.join(quality.failures)})" if quality.failures else ""))
        if result.note:
            self.stdout.write(f"adapter note: {result.note}")
        for pl in result.listings[:5]:
            self.stdout.write(f"  {pl.publication_id}  {pl.native_currency} {pl.native_price}  {pl.neighborhood}  "
                              f"{pl.address_block}")
        if client.missing:
            self.stdout.write(self.style.WARNING(f"{len(client.missing)} request(s) were not in the snapshot: "
                                                 f"{', '.join(client.missing[:3])}"))
        if opts["to_fixtures"]:
            paths = snapshots.to_fixtures(snap, FIXTURES, opts["to_fixtures"])
            self.stdout.write(self.style.SUCCESS(f"{len(paths) - 1} page(s) + manifest written to {FIXTURES}"))


def _when(epoch):
    from datetime import datetime

    return datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M")
