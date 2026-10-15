"""One-glance liveness/health snapshot per site (positive proof of life)."""
from django.core.management.base import BaseCommand

from watcher.models import ListingStatus, Site
from watcher.services.matching import all_matches
from watcher.services.site_trends import degraded_sites


class Command(BaseCommand):
    help = "Print per-site health: enabled, platform, last run/success, counts, matches."

    def handle(self, *args, **options):
        sites = list(Site.objects.all().select_related("health"))
        degraded = degraded_sites([s for s in sites if s.enabled])   # Issue #225: quietly getting worse
        for site in sites:
            h = getattr(site, "health", None)
            counts = {
                s: site.listings.filter(status=s).count()
                for s in (ListingStatus.ACTIVE, ListingStatus.RESERVED, ListingStatus.DELISTED)
            }
            paused = bool(h and h.paused)
            self.stdout.write(
                f"[{site.name}] enabled={site.enabled} platform={site.platform} "
                f"paused={paused}\n"
                f"    last_run={getattr(h, 'last_run_at', None)} "
                f"last_success={getattr(h, 'last_success_at', None)}\n"
                f"    active={counts[ListingStatus.ACTIVE]} "
                f"reserved={counts[ListingStatus.RESERVED]} "
                f"delisted={counts[ListingStatus.DELISTED]}"
            )
            if site.id in degraded:
                self.stdout.write(self.style.WARNING(
                    "    DEGRADED: " + "; ".join(i.text() for i in degraded[site.id])
                    + " (see Sites > the site's health page)"))
        self.stdout.write(self.style.SUCCESS(
            f"\nCurrent stored-criteria matches: {len(all_matches())}"
        ))
        self.stdout.write(_valuation_line())


def _valuation_line():
    """The latest valuation run (Issue #233): when, what the viewer shows, and the backtest numbers."""
    from django.utils import timezone

    from watcher.models import ListingValuation, ValuationRun

    run = ValuationRun.objects.order_by("-created_at", "-id").first()
    if run is None:
        return "Valuation: never run (cycle trains it daily, or: python manage.py value_listings)"
    shown = ("estimates and ranges" if run.passed else "'below expected' flags only" if run.flags_shown
             else "nothing (below the gate)")
    m = run.metrics or {}
    numbers = (f", MAPE {m['mape']:.1%}, coverage {m['coverage']:.1%}"
               if m.get("mape") is not None and m.get("coverage") is not None else "")
    age = timezone.now() - run.created_at
    return (f"Valuation: {run.created_at:%Y-%m-%d %H:%M} ({age.days} day(s) ago), {run.rows} units{numbers}; "
            f"viewer shows {shown}; {ListingValuation.objects.filter(run=run).count()} listings estimated")
