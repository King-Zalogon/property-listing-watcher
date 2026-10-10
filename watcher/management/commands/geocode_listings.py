"""Look up the coordinates of listing addresses in Georef, then copy them onto the listings (#224).

Run on the laptop (the address API is public; this container can't reach it). One GET every 5 s
or more, under the crawl lock; every answer is cached, so stopping and re-running resumes where
it was. A first run over a few thousand addresses takes hours: leave it overnight.

    python manage.py geocode_listings              # everything not asked yet
    python manage.py geocode_listings --limit 30   # a few (what cycle does after each crawl)
    python manage.py geocode_listings --dry-run    # how many are pending, nothing fetched
    python manage.py geocode_listings --retry not_found,ambiguous   # after the lookup improved
"""
from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from watcher.fetch.fetcher import RobotsDisallowed, SiteClient, build_fetcher
from watcher.geo import geocode
from watcher.models import Geocode, Listing, ListingStatus, Site
from watcher.services import crawl_lock


def geocode_pending(limit=None, *, client=None, out=None, retry=()):
    """Look up up to ``limit`` pending addresses (live listings first). Returns (asked, Counter)."""
    live = (ListingStatus.ACTIVE, ListingStatus.RESERVED)
    listings = sorted(Listing.objects.only("id", "status", "address_block", "address_block_key", "neighborhood"),
                      key=lambda li: (li.status not in live, li.pk))
    todo = list(geocode.pending(listings, retry).items())[: limit if limit is not None else None]
    counts = Counter()
    if not todo:
        return 0, counts
    own_client = client is None
    fetcher = None
    if own_client:
        fetcher = build_fetcher()
        client = SiteClient(fetcher, Site(name="Georef", base_url="https://apis.datos.gob.ar"))
    try:
        for i, (key, (params, listing)) in enumerate(todo, 1):
            geo = geocode.lookup(client, key, params, listing)
            counts[geo.status] += 1
            if out and (i % 50 == 0 or i == len(todo)):
                out(f"  {i}/{len(todo)} asked: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    finally:
        if fetcher:
            fetcher.close()
    return len(todo), counts


class Command(BaseCommand):
    help = "Geocode listing addresses with Georef (cached, resumable) and set Listing.lat/lon."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=None, help="Ask at most this many addresses.")
        parser.add_argument("--dry-run", action="store_true", help="Only count what is pending.")
        parser.add_argument("--retry", default="",
                            help="Ask again addresses cached with these statuses, comma-separated "
                                 "(e.g. not_found,ambiguous) after the lookup improved.")

    def handle(self, *args, **opts):
        retry = tuple(r.strip() for r in opts["retry"].split(",") if r.strip())
        unknown = set(retry) - set(Geocode.Status.values)
        if unknown:
            raise CommandError(f"--retry: unknown status {', '.join(sorted(unknown))}; "
                               f"use {', '.join(Geocode.Status.values)}")
        listings = Listing.objects.only("id", "address_block", "address_block_key", "neighborhood")
        todo = geocode.pending(listings, retry)
        n = len(todo) if opts["limit"] is None else min(len(todo), opts["limit"])
        self.stdout.write(f"addresses to look up: {len(todo)} "
                          f"(this run: {n}, at least {n * 5 // 60} min at one request every 5 s)")
        if opts["dry_run"]:
            return
        if n:
            try:
                with crawl_lock.hold("geocode_listings"):
                    geocode_pending(opts["limit"], out=self.stdout.write, retry=retry)
            except RobotsDisallowed as exc:
                raise CommandError(f"Georef's robots.txt disallows {exc}: not geocoding.") from exc
        changed = geocode.apply_geocodes()
        cached = Counter(Geocode.objects.values_list("status", flat=True))
        located = Listing.objects.filter(lat__isnull=False).count()
        self.stdout.write(self.style.SUCCESS(
            f"listings with coordinates: {located} ({changed} changed now). Cache: "
            + ", ".join(f"{k} {v}" for k, v in sorted(cached.items()))))
