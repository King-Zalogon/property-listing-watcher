"""The crawl compliance register: robots decision, terms notes, contact and review date per site (Issue #251)."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from watcher.models import Site, SiteCompliance
from watcher.services.compliance import register_rows, render_markdown


class Command(BaseCommand):
    help = ("Print the compliance register (markdown). With --review SITE, record that you read its terms of use "
            "(--terms), who to contact (--contact) and today as the review date.")

    def add_arguments(self, parser):
        parser.add_argument("--review", metavar="SITE", help="Site name (or id) to mark as reviewed today.")
        parser.add_argument("--terms", default=None, help="What the site's terms say about automated access.")
        parser.add_argument("--contact", default=None, help="Who at the agency to contact about takedowns.")

    def handle(self, *args, **opts):
        if opts["review"]:
            site = Site.objects.filter(name=opts["review"]).first() or (
                Site.objects.filter(pk=opts["review"]).first() if str(opts["review"]).isdigit() else None)
            if site is None:
                raise CommandError(f"No site named or numbered {opts['review']!r}.")
            comp, _ = SiteCompliance.objects.get_or_create(site=site)
            if opts["terms"] is not None:
                comp.terms_notes = opts["terms"]
            if opts["contact"] is not None:
                comp.takedown_contact = opts["contact"]
            comp.last_reviewed_at = timezone.now()
            comp.save()
            self.stdout.write(self.style.SUCCESS(f"{site.name}: marked as reviewed."))
        rows = register_rows(settings.WATCHER["USER_AGENT"])
        self.stdout.write(render_markdown(rows))
        open_items = [r for r in rows if r["enabled"] and r["status"] in ("never reviewed", "review overdue")]
        if open_items:
            self.stdout.write(f"\n{len(open_items)} enabled site(s) need a terms-of-use review.")
