"""Measure the config synthesizer against known adapters (offline).

    python manage.py synth_eval

Each saved catalog page in watcher/tests/fixtures is parsed twice: by its
real adapter (ground truth) and by a spec the synthesizer builds with no
knowledge of the platform. Reports, per page, identity precision and recall, price/currency
agreement and m² coverage. Use it to improve synth.py heuristics and to
check a change doesn't regress other sites.
"""
from django.core.management.base import BaseCommand

from watcher.onboarding.eval import evaluate


class Command(BaseCommand):
    help = "Evaluate the unknown-site config synthesizer on fixture pages."

    def add_arguments(self, parser):
        parser.add_argument("--verbose", action="store_true", help="Print the chosen specs.")

    def handle(self, *args, **opts):
        rows = evaluate()
        self.stdout.write(
            f"{'page':28} {'truth':>5} {'found':>5} {'prec':>6} {'recall':>6} {'prices':>6} {'m2':>5}  card selector")
        for r in rows:
            self.stdout.write(f"{r.page:28} {r.truth:5} {r.found:5} {r.precision:6.0%} {r.recall:6.0%} "
                              f"{r.price_agree:6.0%} {r.m2:5.0%}  {r.card_selector or '-'}")
            if opts["verbose"] and r.spec:
                for name, fs in r.spec["fields"].items():
                    self.stdout.write(f"      {name:15} {fs}")
        mean = sum(r.precision * r.recall * r.price_agree for r in rows) / len(rows)
        self.stdout.write(f"overall (mean precision x recall x price agreement): {mean:.0%}")
