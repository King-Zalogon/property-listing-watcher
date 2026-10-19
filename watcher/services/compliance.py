"""Crawl compliance register and takedown (Issue #251).

A professional crawler can show, per site, what it decided about robots.txt and when, who to contact, and
remove everything it holds about a site in one command when asked to. ``register_rows`` feeds the
``compliance_register`` command; ``takedown`` is behind ``takedown_site``.
"""
from django.db import transaction
from django.utils import timezone

from watcher.fetch.robots import RobotsPolicy
from watcher.models import Geocode, Listing, Property, Site, SiteCompliance

STALE_REVIEW_DAYS = 180


def robots_decision(site, user_agent):
    """('allow-all' | 'rules' | 'unchecked', crawl_delay or None) from the cached robots.txt of a site."""
    if site.robots_checked_at is None:
        return "unchecked", None
    policy = RobotsPolicy(site.robots_body, user_agent)
    return ("rules" if site.robots_body.strip() else "allow-all"), policy.crawl_delay


def register_rows(user_agent, now=None):
    """One dict per site that is (or was) crawled, for the register."""
    now = now or timezone.now()
    rows = []
    for site in Site.objects.order_by("name").select_related("compliance"):
        comp = getattr(site, "compliance", None)
        decision, delay = robots_decision(site, user_agent)
        reviewed = comp.last_reviewed_at if comp else None
        if comp and comp.takedown_at:
            status = "taken down"
        elif not site.enabled:
            status = "disabled"
        elif reviewed is None:
            status = "never reviewed"
        elif (now - reviewed).days > STALE_REVIEW_DAYS:
            status = "review overdue"
        else:
            status = "reviewed"
        rows.append({
            "site": site.name, "host": site.base_url, "enabled": site.enabled,
            "robots": decision, "robots_checked_at": site.robots_checked_at, "crawl_delay": delay,
            "terms_notes": comp.terms_notes if comp else "", "contact": comp.takedown_contact if comp else "",
            "last_reviewed_at": reviewed, "status": status,
        })
    return rows


def render_markdown(rows):
    def day(value):
        return value.date().isoformat() if value else "-"

    lines = ["| Site | Enabled | robots.txt | Checked | Crawl-delay | Reviewed | Status | Terms notes |",
             "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(
            f"| {r['site']} | {'yes' if r['enabled'] else 'no'} | {r['robots']} | {day(r['robots_checked_at'])} | "
            f"{r['crawl_delay'] if r['crawl_delay'] else '-'} | {day(r['last_reviewed_at'])} | {r['status']} | "
            f"{(r['terms_notes'] or '-').replace('|', '/')} |")
    return "\n".join(lines)


@transaction.atomic
def takedown(site, reason=""):
    """Disable the site and delete everything scraped from it. Returns what was removed.

    Listings go with their observations, duplicate flags, notifications and valuations (cascade); a Property
    left with no listing is removed; geocoded addresses no remaining listing uses are dropped. The Site row
    stays, disabled, so the site is not re-added by a roster sync; the takedown is recorded in the register."""
    listings = Listing.objects.filter(site=site)
    removed = {"listings": listings.count()}
    listings.delete()
    removed["properties"] = Property.objects.filter(listings__isnull=True).delete()[0]
    removed["geocodes"] = _drop_unused_geocodes()
    site.enabled = False
    site.save(update_fields=["enabled", "updated_at"])
    comp, _ = SiteCompliance.objects.get_or_create(site=site)
    comp.takedown_at = timezone.now()
    comp.takedown_reason = reason
    comp.save()
    return removed


def _drop_unused_geocodes():
    from watcher.geo.geocode import query_for

    used = set()
    for listing in Listing.objects.iterator():
        q = query_for(listing)
        if q:
            used.add(q[0])
    stale = [g.pk for g in Geocode.objects.only("query") if g.query not in used]
    return Geocode.objects.filter(pk__in=stale).delete()[0] if stale else 0
