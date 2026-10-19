"""Is a site quietly getting worse? (Issue #225.)

The run gates (``run_quality``, ``site_quality``) catch a breakage within one run: a catalog that
halves, cards without prices. A slower decay passes every gate: a selector that stops reading the
surface on a third of the cards, an index page that drops a category. This compares a site's
latest complete run with its own recent history, using the median and the median absolute
deviation (MAD), so one odd run in the baseline doesn't move it.

A metric is **degraded** when it is below the baseline median by at least a material amount
(``MIN_COUNT_DROP`` of the listings, ``MIN_COVERAGE_DROP`` of coverage) *and* far outside the
site's usual spread (robust z <= -``Z``; a baseline that never varies counts as far outside).
Read-only: it only reads ``SiteRun`` rows, so it can run anywhere.
"""
from dataclasses import dataclass
from statistics import median

from ..models import SiteRun

WINDOW = 20             # latest complete runs considered (the newest one is the run judged)
MIN_BASELINE = 5        # fewer earlier runs than this: no verdict yet
Z = 3.5                 # robust z-score threshold (Iglewicz & Hoaglin)
MIN_COUNT_DROP = 0.2    # listings: at least 20% fewer than usual
MIN_COVERAGE_DROP = 0.15  # coverage: at least 15 points lower than usual

# metric -> (label, how to read it from a SiteRun, is it a share 0..1)
METRICS = {
    "listings": ("listings", lambda r: r.quality_metrics.get("valid_count", r.seen), False),
    "price": ("price coverage", lambda r: r.quality_metrics.get("price_coverage"), True),
    "area": ("surface coverage", lambda r: r.quality_metrics.get("area_coverage"), True),
    "location": ("location coverage", lambda r: r.quality_metrics.get("location_coverage"), True),
    "type": ("type coverage", lambda r: r.quality_metrics.get("type_coverage"), True),
}


@dataclass
class Degradation:
    metric: str
    label: str
    value: float
    usual: float
    share: bool

    def text(self):
        if self.share:
            return f"{self.label} {self.value:.0%} (usually {self.usual:.0%})"
        return f"{self.label} {self.value:.0f} (usually {self.usual:.0f})"


def complete_runs(site, window=WINDOW):
    """The site's latest complete, successful runs, newest first (incomplete ones see fewer cards)."""
    return list(SiteRun.objects.filter(site=site, outcome=SiteRun.Outcome.OK)
                .select_related("run").order_by("-run__started_at", "-id")[:window])


def degradations(runs):
    """[Degradation] of ``runs[0]`` against ``runs[1:]`` (newest first)."""
    if len(runs) <= MIN_BASELINE:
        return []
    out = []
    for metric, (label, read, share) in METRICS.items():
        latest = read(runs[0])
        history = [v for v in (read(r) for r in runs[1:]) if v is not None]
        if latest is None or len(history) < MIN_BASELINE:
            continue
        usual = median(history)
        if usual <= 0:
            continue
        drop = (usual - latest) if share else (usual - latest) / usual
        if drop < (MIN_COVERAGE_DROP if share else MIN_COUNT_DROP):
            continue
        mad = median(abs(v - usual) for v in history)
        if mad and 0.6745 * (latest - usual) / mad > -Z:
            continue                      # within this site's usual spread
        out.append(Degradation(metric, label, float(latest), float(usual), share))
    return out


def degraded_sites(sites, window=WINDOW):
    """{site id: [Degradation]} for the given sites that are degraded now. One query for all of them
    (the Sites page must not grow a query per site)."""
    ids = [s.id for s in sites]
    if not ids:
        return {}
    by_site = {}
    for r in (SiteRun.objects.filter(site_id__in=ids, outcome=SiteRun.Outcome.OK)
              .only("site_id", "seen", "quality_metrics").order_by("site_id", "-run__started_at", "-id")):
        runs = by_site.setdefault(r.site_id, [])
        if len(runs) < window:
            runs.append(r)
    found = {}
    for site_id, runs in by_site.items():
        issues = degradations(runs)
        if issues:
            found[site_id] = issues
    return found
