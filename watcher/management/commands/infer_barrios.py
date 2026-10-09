"""Fill in the barrio of listings that publish none, from the same street block (Issue #224).

``run_watch`` does this after every crawl; run it by hand after an import, or with ``--eval`` to
see how often the inference agrees with the barrios sites do publish (leave-one-out).
"""
from django.core.management.base import BaseCommand

from watcher.geo import gazetteer
from watcher.models import Listing


class Command(BaseCommand):
    help = "Infer missing barrios from other listings on the same street block (--eval: accuracy)."

    def add_arguments(self, parser):
        parser.add_argument("--eval", action="store_true",
                            help="Leave-one-out accuracy and coverage on listings that publish a barrio.")
        parser.add_argument("--dry-run", action="store_true", help="Report without saving.")
        parser.add_argument("--errors", type=int, default=10, help="With --eval: wrong inferences to list.")

    def handle(self, *args, **options):
        if options["eval"]:
            listings = list(Listing.objects.select_related("site"))
            correct, wrong, unknown, errors = gazetteer.evaluate(listings)
            total = correct + wrong + unknown
            if not total:
                self.stdout.write("No listing publishes both a CABA barrio and a street number yet.")
                return
            answered = correct + wrong
            accuracy = f"{correct / answered:.1%}" if answered else "n/a"
            self.stdout.write(f"listings with a published barrio and an address: {total}")
            self.stdout.write(f"inferred {answered} ({answered / total:.1%} coverage): "
                              f"{correct} right, {wrong} wrong -> accuracy {accuracy}; {unknown} left unknown")
            for li, found in errors[: options["errors"]]:
                self.stdout.write(f"  {li.pk} {li.site.name}: {li.address_block!r} published "
                                  f"{li.neighborhood_published!r}, inferred {found.barrio} ({found.how})")
            return
        stats = gazetteer.infer_all(dry_run=options["dry_run"])
        self.stdout.write(f"{'(dry run) ' if options['dry_run'] else ''}inferred {stats['inferred']}, "
                          f"cleared {stats['cleared']}, unchanged {stats['unchanged']}")
