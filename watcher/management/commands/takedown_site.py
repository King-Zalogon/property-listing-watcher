"""Honour a takedown request: disable a site and purge everything scraped from it (Issue #251)."""
from django.core.management.base import BaseCommand, CommandError

from watcher.cloud.client import CloudClient, CloudError
from watcher.models import Site
from watcher.services import crawl_lock, preflight
from watcher.services.compliance import takedown


class Command(BaseCommand):
    help = ("Disable a site and delete its listings, observations and derived rows. Dry-run unless --yes. "
            "--cloud also removes the site's rows from the Supabase copy (needs the service_role key).")

    def add_arguments(self, parser):
        parser.add_argument("site", help="Site name or id.")
        parser.add_argument("--reason", default="", help="Why (kept in the compliance register).")
        parser.add_argument("--cloud", action="store_true", help="Also delete the site from the cloud copy.")
        parser.add_argument("--yes", action="store_true", help="Do it (without this nothing is changed).")

    def handle(self, *args, **opts):
        preflight.require_migrated()
        ref = opts["site"]
        site = Site.objects.filter(name=ref).first() or (
            Site.objects.filter(pk=ref).first() if ref.isdigit() else None)
        if site is None:
            raise CommandError(f"No site named or numbered {ref!r}.")
        count = site.listings.count()
        if not opts["yes"]:
            self.stdout.write(f"Would disable {site.name} and delete {count} listing(s) and everything derived "
                              "from them. Run again with --yes to do it.")
            return
        try:
            with crawl_lock.hold("takedown_site"):      # never while a crawl is writing
                removed = takedown(site, opts["reason"])
        except crawl_lock.CrawlBusy as exc:
            raise CommandError(f"A crawl is running ({exc}); try again when it ends.") from exc
        self.stdout.write(self.style.SUCCESS(
            f"{site.name}: disabled; removed {removed['listings']} listing(s), "
            f"{removed['properties']} property row(s), {removed['geocodes']} unused geocode(s)."))
        if opts["cloud"]:
            try:
                with CloudClient() as client:
                    client.delete("sites", {"id": f"eq.{site.pk}"})     # listings and prices cascade in Postgres
            except CloudError as exc:
                raise CommandError(f"Local purge done, cloud delete failed: {exc}") from exc
            self.stdout.write(self.style.SUCCESS("Removed from the cloud copy as well."))
        else:
            self.stdout.write("The Supabase copy keeps this site's rows until you run again with --cloud.")
