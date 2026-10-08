"""Train, backtest and store estimates (Issue #233). Offline only: ``manage.py value_listings``,
never from a scheduled crawl."""
import math
from decimal import Decimal

from django.db import transaction

from . import model
from .features import scoring_rows, training_rows


def _clean(metrics):
    return {k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in vars(metrics).items()}


def run_valuation(*, folds=4, alpha=model.ALPHA, dry_run=False):
    """Backtest, then estimate every live sale listing out of fold. Returns (ValuationRun, estimates)."""
    from ..models import ListingValuation, ValuationRun

    training = training_rows()
    run = ValuationRun(rows=len(training), alpha=alpha)
    if len(training) < model.GATE["min_rows"]:
        run.note = f"only {len(training)} units with a plausible USD price and a surface; need {model.GATE['min_rows']}"
        metrics = model.Metrics()
    else:
        metrics = model.backtest(training, folds=folds, alpha=alpha)
        run.passed = metrics.passes(rows=len(training))
        if not run.passed:
            run.note = (f"backtest MAPE {metrics.mape:.1%}, coverage {metrics.coverage:.1%}: outside the gate "
                        f"(MAPE <= {model.GATE['max_mape']:.0%}, coverage {model.GATE['coverage']})")
    run.metrics = _clean(metrics)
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
