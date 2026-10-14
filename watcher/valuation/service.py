"""Train, backtest and store estimates (Issue #233). Offline only: ``manage.py value_listings``,
never from a scheduled crawl."""
import math
from decimal import Decimal

from django.db import transaction

from . import model
from .features import Exclusions, scoring_rows, training_rows


def _clean(metrics):
    """The metrics as JSON: no NaN, no per-row results, plus the error by kind / zone / site."""
    out = {k: (None if isinstance(v, float) and math.isnan(v) else v)
           for k, v in vars(metrics).items() if k != "results"}
    out["by"] = {name: [list(g) for g in model.breakdown(metrics.results, fn, min_n=20)][:15]
                 for name, fn in model.DIAGNOSES.items() if name != "location"}
    return out


def run_valuation(*, folds=4, alpha=model.ALPHA, dry_run=False):
    """Backtest, then estimate every live sale listing out of fold. Returns (ValuationRun, estimates)."""
    from ..models import ListingValuation, ValuationRun

    excluded = Exclusions()
    training = training_rows(excluded)
    run = ValuationRun(rows=len(training), alpha=alpha)
    run.excluded = excluded
    if len(training) < model.GATE["min_rows"]:
        run.note = f"only {len(training)} units with a plausible USD price and a surface; need {model.GATE['min_rows']}"
        metrics = model.Metrics()
    else:
        metrics = model.backtest(training, folds=folds, alpha=alpha)
        run.passed = metrics.passes(rows=len(training))
        run.flags_shown = not run.passed and metrics.passes_flags(rows=len(training))
        if not run.passed:
            run.note = (f"backtest MAPE {metrics.mape:.1%}, coverage {metrics.coverage:.1%}: outside the gate "
                        f"(MAPE <= {model.GATE['max_mape']:.0%}, coverage {model.GATE['coverage']})")
    run.metrics = _clean(metrics)
    run.metrics["excluded"] = dict(excluded.reasons)
    run.backtest = metrics          # with the per-unit results, for --diagnose (not stored)
    estimates = model.out_of_fold(training, scoring_rows(), alpha=alpha) if run.rows >= model.GATE["min_rows"] else {}
    if dry_run:
        return run, estimates
    with transaction.atomic():
        run.save()
        ListingValuation.objects.all().delete()
        ListingValuation.objects.bulk_create(
            [ListingValuation(listing_id=lid, run=run, estimate_usd=Decimal(round(e)),
                              low_usd=Decimal(round(lo)), high_usd=Decimal(round(min(hi, 1e13))))
             for lid, (e, lo, hi) in estimates.items() if math.isfinite(e)],
            batch_size=500)
    return run, estimates


def valuation_due(now=None):
    """True when no valuation ran within ``VALUATION_EVERY_DAYS`` (0 = only by hand). cycle retrains
    then, so new listings are estimated (or flagged) without the owner running value_listings."""
    from datetime import timedelta

    from django.conf import settings
    from django.utils import timezone

    from ..models import ValuationRun

    every = settings.WATCHER.get("VALUATION_EVERY_DAYS", 1)
    if every <= 0:
        return False
    latest = ValuationRun.objects.order_by("-created_at").values_list("created_at", flat=True).first()
    # A little slack so a run at 13:00 is due again at the next day's 13:00 cycle.
    return latest is None or latest < (now or timezone.now()) - timedelta(days=every) + timedelta(hours=1)
