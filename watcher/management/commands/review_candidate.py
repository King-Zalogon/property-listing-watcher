"""Check one registered review-only catalog sample without enabling or storing listings."""
from urllib.parse import urlsplit

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from watcher.fetch.fetcher import RobotsDisallowed, SiteClient, build_fetcher
from watcher.job_limits import JOB_INTERVAL
from watcher.models import RosterCandidate, Site
from watcher.onboarding.propiedades import review_script, script_url
from watcher.onboarding.synth import synthesize
from watcher.services import crawl_lock, preflight
from watcher.services.agency_list import normalize_url
from watcher.services.roster_queue import review_entries
from watcher.services.site_identity import find_existing_site


class Command(BaseCommand):
    help = "Check a review-only catalog once per hour at most. Never enable the site."

    def add_arguments(self, parser):
        parser.add_argument("url")

    def handle(self, *args, **options):
        preflight.require_migrated()
        url = normalize_url(options["url"])
        entry = review_entries().get(url)
        if not entry:
            raise CommandError("Expected a registered review-only candidate.")
        catalog = urlsplit(entry["listing_url"])
        if catalog.scheme != "https" or catalog[:2] != urlsplit(url)[:2] or catalog.username:
            raise CommandError("The catalog must use the registered HTTPS origin.")
        try:
            with crawl_lock.hold("review_candidate"):
                self.check_candidate(url, entry)
        except crawl_lock.CrawlBusy as exc:
            crawl_lock.busy_exit(self, exc)

    def check_candidate(self, url, entry):
        if find_existing_site(url):
            raise CommandError("Site already registered.")
        pending = RosterCandidate.Status.NEEDS_REVIEW
        candidate, _ = RosterCandidate.objects.get_or_create(url=url, defaults={"status": pending})
        if candidate.decided_at or candidate.status != pending:
            raise CommandError("Existing decision preserved.")
        now = timezone.now()
        if candidate.checked_at and now < candidate.checked_at + JOB_INTERVAL:
            raise CommandError("Already checked in the last hour.")
        # Reserve before any I/O so failures and interrupted runs also respect the interval.
        candidate.checked_at = now
        candidate.checks += 1
        candidate.reason = "Review-only sample started. Not enabled."
        candidate.listing_count = None
        candidate.complete = False
        candidate.save()
        try:
            with build_fetcher(max_retries=1) as fetcher:
                site = Site(name=entry["name"], base_url=url)
                client = SiteClient(fetcher, site)
                response = client.get(entry["listing_url"])
                if response.status_code != 200:
                    candidate.reason = f"Catalog HTTP {response.status_code}. Not enabled."
                elif entry.get("catalog_script") and (script := script_url(
                    response.text, entry["listing_url"], entry["catalog_script"]
                )):
                    candidate.listing_count, candidate.reason = review_script(client, script, url)
                else:
                    _, score = synthesize(response.text, index_url=urlsplit(entry["listing_url"]).path, base_url=url)
                    candidate.listing_count = score.cards
                    candidate.reason = (f"First page only: {score.cards} recognized cards, prices {score.price:.0%}, "
                                        f"types {score.kind:.0%}. Verify sale scope and pagination before approval.")
        except RobotsDisallowed:
            candidate.reason = "Robots policy unavailable or disallows the catalog. Not enabled."
        except Exception as exc:
            candidate.reason = f"Sample failed ({type(exc).__name__}). Not enabled."
        candidate.save(update_fields=["reason", "listing_count", "updated_at"])
        self.stdout.write(f"{entry['name']} [needs-review] {candidate.reason}")
