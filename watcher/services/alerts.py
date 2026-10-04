"""Turn this run's results into private alerts — once per event.

Triggers (only for criteria-matching listings):
  - new match (a matching listing not yet alerted)
  - price drop on a tracked match
  - reserved -> active reopen (an opportunity reopening)
  - a pending DuplicateFlag needing review
Idempotency is enforced by the Notification table (unique kind+key), so the same
event never alerts twice across runs.
"""
from dataclasses import dataclass

from django.conf import settings
from django.template.defaultfilters import floatformat
from django.urls import reverse

from ..models import DuplicateFlag, ListingStatus, Notification, SiteHealth
from ..notify import AlertItem, build_notifier
from .matching import all_matches


@dataclass
class _Event:
    kind: str
    key: str
    item: AlertItem


def _app_url(name, *args):
    return settings.WATCHER["APP_URL"] + reverse(f"watcher:{name}", args=args)


def _match_item(match, headline, kind):
    listing, obs = match.listing, match.observation
    # Same es-ar grouping as the UI ("USD 78.500").
    price = f"USD {floatformat(match.usd_price, '0g')}" if match.usd_price is not None else "price ?"
    approx = " (approx.)" if match.converted else ""
    reserved = " [RESERVED]" if match.status == ListingStatus.RESERVED else ""
    title = f"{headline}: {listing.property_type} · {listing.neighborhood} · {price}{approx}{reserved}"
    vs_area = ""
    if match.vs_area_pct is not None:
        vs_area = f" · {match.vs_area_pct:+.0f}% vs area"
    detail = (
        f"{listing.address_block or '(no address)'} · {obs.match_m2 or '?'} {obs.surface_kind} · "
        f"rooms {obs.rooms or '?'} · {listing.site.name} · by {listing.source_agency}{vs_area}"
    )
    return AlertItem(kind=kind, title=title, detail=detail, url=listing.canonical_url,
                     app_url=_app_url("listing", listing.pk))


def reset_stale_new_match(matches):
    """Drop new_match records for listings no longer matching, so a property that
    leaves the criteria band and later re-enters alerts again (per-event, not
    once-ever-per-listing)."""
    current = {str(m.listing.id) for m in matches}
    Notification.objects.filter(kind="new_match").exclude(key__in=current).delete()


def collect_events(reports, matches=None):
    """Build the full candidate event list (before idempotency filtering)."""
    if matches is None:
        matches = all_matches()
    reopened_ids = {l.id for r in reports for l in r.reopened}
    price_drops = {}
    for r in reports:
        for ch in r.price_changes:
            if ch.direction == "down":
                price_drops[ch.listing_id] = ch

    # A site that was just auto-enabled stays quiet until its probation runs pass the quality
    # gates (Issue #108): if its parser turns out to be wrong, no false alert ever went out.
    on_probation = set(SiteHealth.objects.filter(probation_runs_left__gt=0).values_list("site_id", flat=True))
    events = []
    for match in matches:
        lid = match.listing.id
        if match.listing.site_id in on_probation:
            continue
        # A dismissed listing stays quiet; a price drop restores it during
        # ingest (before alerts run), so drops still get through.
        if match.dismissed:
            continue
        events.append(_Event("new_match", str(lid), _match_item(match, "NEW MATCH", "new_match")))
        if lid in price_drops:
            ch = price_drops[lid]
            pct = f" {ch.pct:.0f}%" if ch.pct is not None else ""
            events.append(_Event(
                "price_drop", f"{lid}:{ch.new_price}",
                _match_item(match, f"PRICE DROP{pct}", "price_drop"),
            ))
        if lid in reopened_ids:
            events.append(_Event(
                "reopened", f"{lid}:{match.observation.id}",
                _match_item(match, "REOPENED (was reserved)", "reopened"),
            ))

    pending = (DuplicateFlag.objects.filter(status=DuplicateFlag.Status.PENDING)
               .select_related("listing_a__site", "listing_b__site"))
    for flag in pending:
        a, b = flag.listing_a, flag.listing_b
        events.append(_Event(
            "duplicate", str(flag.id),
            AlertItem(
                kind="duplicate",
                title=(f"DUPLICATE to review: {a.address_block or a.publication_id} "
                       f"({a.site.name} ~ {b.site.name})"),
                detail=flag.match_reason,
                url="",
                app_url=_app_url("duplicates"),
            ),
        ))
    return events


def _new_events(events):
    new = []
    for e in events:
        if not Notification.objects.filter(kind=e.kind, key=e.key).exists():
            new.append(e)
    return new


# More new duplicate flags than this in one run are announced as a single summary item: a first crawl
# of a big site can raise hundreds, and a flood buries the matches (Issue #129).
DUPLICATE_DIGEST_AT = 5


def _digest_items(events):
    """The items to send: every event individually, except that a flood of new duplicate flags
    becomes one summary line linking to the Duplicates page."""
    dups = [e for e in events if e.kind == "duplicate"]
    if len(dups) <= DUPLICATE_DIGEST_AT:
        return [e.item for e in events]
    summary = AlertItem(
        kind="duplicate", title=f"{len(dups)} possible duplicates to review",
        detail="Listings that look like the same property on different sites.", url="",
        app_url=_app_url("duplicates"))
    return [e.item for e in events if e.kind != "duplicate"] + [summary]


def run_alerts(reports, notifier=None):
    """Send one notification for all not-yet-alerted events; record them. Returns the item count."""
    matches = all_matches()
    reset_stale_new_match(matches)
    events = _new_events(collect_events(reports, matches))
    if not events:
        return 0
    items = _digest_items(events)
    notifier = notifier or build_notifier()
    notifier.send(f"Property Watcher: {len(items)} update(s)", items)
    # Every flag's key is recorded, grouped or not, so nothing re-alerts on the next run.
    Notification.objects.bulk_create(
        [Notification(kind=e.kind, key=e.key) for e in events]
    )
    return len(items)
