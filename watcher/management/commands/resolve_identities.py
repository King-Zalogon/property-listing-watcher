"""Group listings into Properties and refresh the duplicate review queue (Issue #232).

Runs at the end of every crawl; this command runs it on demand, or explains one listing.
"""
from django.core.management.base import BaseCommand

from watcher.identity.resolve import resolve


class Command(BaseCommand):
    help = "Score cross-site listing pairs, link near-certain ones, queue doubtful ones for review."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Score and cluster without writing.")
        parser.add_argument("--explain", type=int, metavar="LISTING_ID",
                            help="Print every scored pair that involves this listing.")
        parser.add_argument("--list", choices=("auto", "review"),
                            help="Also print the pairs that would be linked (auto) or reviewed.")

    def handle(self, *args, **options):
        result = resolve(dry_run=options["dry_run"] or options["explain"] is not None)
        if options["explain"] is not None:
            self._explain(result, options["explain"])
            return
        verb = "would link" if options["dry_run"] else "linked"
        groups = len(set(result.clusters.values()))
        self.stdout.write(self.style.SUCCESS(
            f"{len(result.pairs)} pair(s) scored; {verb} {len(result.linked)} automatically; "
            f"{len(result.review)} in the review band ({len(result.new_pending)} new this run); "
            f"{len(result.rejected)} stale flag(s) dropped; "
            f"{len(result.clusters)} live listing(s) in {groups} propert(ies). "
            f"Learned m from {result.params.labelled_matches} confirmed pair(s) and u from "
            f"{result.params.labelled_non_matches} candidate pair(s)."))
        if options["list"]:
            self._list(result.linked if options["list"] == "auto" else result.review)

    def _list(self, pairs):
        from watcher.models import Listing
        listings = Listing.objects.in_bulk({i for p in pairs for i in (p.a, p.b)})
        for p in sorted(pairs, key=lambda p: -p.score.probability):
            a, b = listings[p.a], listings[p.b]
            levels = " ".join(f"{k}={v or '-'}" for k, v in p.vector.items())
            self.stdout.write(f"\n{p.a}~{p.b} {p.score.probability:.1%}{' relist' if p.relist else ''}\n"
                              f"  {a.site.name}: {a.property_type} · {a.address_block}\n"
                              f"  {b.site.name}: {b.property_type} · {b.address_block}\n  {levels}")

    def _explain(self, result, listing_id):
        pairs = [p for p in result.pairs if listing_id in (p.a, p.b)]
        if not pairs:
            self.stdout.write(f"Listing {listing_id}: no candidate pairs (no other site lists its block).")
            return
        for p in sorted(pairs, key=lambda p: -p.score.probability):
            other = p.b if p.a == listing_id else p.a
            e = p.score.explanation
            self.stdout.write(f"vs {other}: {p.score.probability:.1%} (weight {e['weight']:+.2f} = prior "
                              f"{e['prior_weight']:+.2f}" + "".join(
                                  f", {f['feature']} {f['level'] or '-'} {f['weight']:+.2f}"
                                  for f in e["features"]) + ")" + (" AUTO" if p.auto else ""))
