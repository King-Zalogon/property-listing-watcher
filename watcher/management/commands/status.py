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
