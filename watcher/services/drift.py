"""Structural drift detection per site (Issue #250), raised before a parser fails.

Every crawl keeps the shape of the first catalog page it read (``Fetcher`` -> ``CrawlTelemetry.entry_shape``).
``observe`` compares it with the site's baseline (``SiteDrift``):

- similar (>= ``DRIFT_MIN_SIMILARITY``): healthy; once it is *very* similar the baseline follows it, so slow, benign
  evolution never accumulates into a flag;
- too different: ``flagged`` with a reason (the health alert says so). If the parser still passes every quality gate
  on the new structure for ``ADOPT_AFTER`` runs in a row, the new structure is adopted as the baseline and the
  flag clears (a redesign the parser survives is not a problem); a run that fails the gates is a breakage,
  handled by the existing pause/repair flow, and keeps the flag.

It never pauses a site or blocks ingest: it is an early warning, not a gate. Pure bookkeeping on one row.
"""
from django.conf import settings
from django.utils import timezone

from ..fetch.shape import similarity
from ..models import SiteDrift

ADOPT_AFTER = 3          # clean runs on the new structure before it becomes the baseline
REFRESH_ABOVE = 0.9      # a page this similar to the baseline refreshes it (tracks small, benign evolution)


def min_similarity():  # noqa: D103
    return settings.WATCHER.get("DRIFT_MIN_SIMILARITY", 0.7)


def observe(site, shape, *, clean):
    """Record this run's page shape. ``clean`` = the run passed the quality gates. Returns the SiteDrift row, or
    None when there is no shape to judge (no page read, or a non-HTML/JSON body)."""
    if not shape:
        return None
    now = timezone.now()
    drift, _ = SiteDrift.objects.get_or_create(site=site)
    if not drift.baseline_shape:
        drift.baseline_shape, drift.baseline_at = shape, now
        drift.similarity = 1.0
        drift.save()
        return drift

    score = similarity(drift.baseline_shape, shape)
    drift.similarity = round(score, 3)
    if score >= min_similarity():
        if score >= REFRESH_ABOVE:
            drift.baseline_shape, drift.baseline_at = shape, now
        drift.flagged, drift.reason = False, ""
        drift.candidate_shape, drift.candidate_runs = [], 0
    else:
        if not drift.flagged:
            drift.flagged, drift.flagged_at = True, now
        drift.reason = (f"the catalog page's structure is {score:.0%} like its usual one "
                        f"(alert below {min_similarity():.0%}): a redesign or a template change")
        same_candidate = drift.candidate_shape and similarity(drift.candidate_shape, shape) >= min_similarity()
        drift.candidate_runs = drift.candidate_runs + 1 if (clean and same_candidate) else (1 if clean else 0)
        drift.candidate_shape = shape if clean else []
        if drift.candidate_runs >= ADOPT_AFTER:
            drift.baseline_shape, drift.baseline_at = shape, now
            drift.flagged, drift.reason = False, ""
            drift.candidate_shape, drift.candidate_runs = [], 0
            drift.similarity = 1.0
    drift.save()
    return drift


def flagged_sites(sites):
    """{site id: reason} for the given sites whose structure is currently flagged."""
    ids = [s.pk for s in sites]
    return dict(SiteDrift.objects.filter(site_id__in=ids, flagged=True).values_list("site_id", "reason"))
