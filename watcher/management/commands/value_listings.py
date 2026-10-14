"""Train the valuation model, backtest it, and estimate every live sale listing (Issue #233).

Offline and on demand (never during a scheduled crawl). Estimates are stored either way, but the
viewer only shows them when the backtest meets the gate (``watcher.valuation.model.GATE``).
Model card: docs/valuation/MODEL_CARD.md.
"""
from django.core.management.base import BaseCommand

from watcher.valuation import model
from watcher.valuation.features import PLAUSIBLE_USD_M2
from watcher.valuation.service import run_valuation


def _pct(value):
    return "n/a" if value is None else f"{value:.1%}"


class Command(BaseCommand):
    help = "Train + backtest the valuation model and estimate live sale listings."

    def add_arguments(self, parser):
        parser.add_argument("--folds", type=int, default=4, help="Temporal backtest folds (default 4).")
        parser.add_argument("--dry-run", action="store_true", help="Report without saving estimates.")
        parser.add_argument("--diagnose", action="store_true",
                            help="Backtest error by kind, zone, site, location and listing month.")

    def handle(self, *args, **options):
        run, estimates = run_valuation(folds=options["folds"], dry_run=options["dry_run"])
        m = run.metrics
        self.stdout.write(f"units trained on: {run.rows}")
        for reason, n in sorted(run.metrics.get("excluded", {}).items(), key=lambda kv: -kv[1]):
            self.stdout.write(f"  left out: {n:5} {reason}")
        if m.get("n"):
            self.stdout.write(f"backtest on {m['n']} later units: MAPE {_pct(m['mape'])} "
                              f"(median {_pct(m['median_ape'])}), {1 - run.alpha:.0%} interval coverage "
                              f"{_pct(m['coverage'])}, median width {_pct(m['median_width'])}")
            for f in m["folds"]:
                self.stdout.write(f"  train {f['train']:5} -> test {f['test']:4} ({f['from'][:10]}..{f['to'][:10]}): "
                                  f"MAPE {_pct(f['mape'])}, coverage {_pct(f['coverage'])}")
        gate = model.GATE
        verdict = (self.style.SUCCESS("PASSED: estimates will be shown") if run.passed
                   else self.style.WARNING(f"FLAGS ONLY: {run.note}; the interval is calibrated, so listings "
                                           "under its floor are flagged 'below expected', with no price")
                   if run.flags_shown else self.style.WARNING(f"NOT SHOWN: {run.note}"))
        self.stdout.write(f"gate (>= {gate['min_rows']} units, MAPE <= {gate['max_mape']:.0%}, "
                          f"coverage {gate['coverage'][0]:.0%}-{gate['coverage'][1]:.0%}): {verdict}")
        self.stdout.write(f"{'(dry run) ' if options['dry_run'] else ''}live listings estimated: {len(estimates)}")
        if options["diagnose"]:
            self._diagnose(run.backtest)
            self._exclusions(run.excluded)

    def _diagnose(self, metrics):
        if not metrics.results:
            self.stdout.write("Nothing to diagnose: the backtest did not run.")
            return
        for name, group in model.DIAGNOSES.items():
            rows = model.breakdown(metrics.results, group, min_n=15)
            self.stdout.write(f"\nby {name} (worst first, groups of >= 15 tested units):")
            self.stdout.write(f"  {'':34} {'n':>5} {'MAPE':>7} {'median':>7} {'covered':>8}")
            for label, n, mape, median, coverage in rows[:20]:
                self.stdout.write(f"  {str(label)[:34]:34} {n:5} {_pct(mape):>7} {_pct(median):>7} {_pct(coverage):>8}")
            if len(rows) > 20:
                self.stdout.write(f"  ... {len(rows) - 20} more")

    def _exclusions(self, excluded):
        if excluded.other_types:
            self.stdout.write("\nproperty types read as 'otro' (not valued; most common first):")
            for raw, n in excluded.other_types.most_common(30):
                self.stdout.write(f"  {n:5}  {raw}")
        for reason, sites in sorted(excluded.by_site.items()):
            self.stdout.write(f"\n{reason}, by site (fix the site's spec to recover them):")
            for site, n in sites.most_common(12):
                self.stdout.write(f"  {n:5}  {site}")
        if excluded.implausible:
            lo, hi = PLAUSIBLE_USD_M2
            self.stdout.write(f"\nimplausible USD/m² (outside {lo}-{hi}) by site, with examples:")
            for site, items in excluded.implausible_by_site()[:12]:
                self.stdout.write(f"  {site}: {len(items)}")
                for pk, address, price, m2, basis in items[:3]:
                    self.stdout.write(f"      #{pk} {address[:40]!r}: USD {price:,.0f} / {m2} m² {basis or '?'}"
                                      f" = USD {price / m2:,.0f}/m²")
