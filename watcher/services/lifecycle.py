"""The append-only life of a listing (Issue #244): record what changed, answer what it adds up to.

``record_scrape`` is called by ingest once per listing per run; ``record_delisting`` for the absence rule.
``lifecycle_facts`` reads the log. Nothing here edits or deletes an event.
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from ..models import ListingEvent, ListingStatus, Observation

Kind = ListingEvent.Kind
# Attributes whose change is worth remembering, read from the listing before/after an update.
LISTING_FIELDS = ("neighborhood", "property_type")
OBSERVATION_FIELDS = ("covered_m2", "total_m2", "rooms")


def _text(value):
    if value is None:
        return ""
    if isinstance(value, Decimal):
        value = value.normalize()
        return format(value, "f")
    return str(value)


def _price_event(listing, old_obs, new_obs, at):
    """A price cut/raise event between two observations on their native amount, or None."""
    if (old_obs is None or old_obs.native_price is None or new_obs.native_price is None
            or old_obs.native_currency != new_obs.native_currency
            or new_obs.native_price == old_obs.native_price or not old_obs.native_price):
        return None
    pct = float((new_obs.native_price - old_obs.native_price) / old_obs.native_price * 100)
    return ListingEvent(
        listing=listing, at=at, kind=Kind.PRICE_CUT if pct < 0 else Kind.PRICE_RAISE, field="price",
        old=_text(old_obs.native_price), new=_text(new_obs.native_price),
        currency=new_obs.native_currency, pct=round(pct, 2))


def _status_events(listing, previous, current, at):
    if previous == current:
        return []
    events = [ListingEvent(listing=listing, at=at, kind=Kind.STATUS, field="status", old=previous, new=current)]
    if current == ListingStatus.ACTIVE and previous == ListingStatus.DELISTED:
        events.append(ListingEvent(listing=listing, at=at, kind=Kind.RELISTED, field="status",
                                   old=previous, new=current))
    return events


def record_scrape(listing, *, created, previous_status, before, new_obs, old_obs, at=None):
    """Append the events one scrape implies. ``before`` = {field: value} of the listing's tracked fields before the
    update (ignored for a new listing); ``old_obs`` = the observation before ``new_obs`` (None for a new listing)."""
    at = at or timezone.now()
    if created:
        return [ListingEvent.objects.create(listing=listing, at=listing.first_seen, kind=Kind.FIRST_SEEN,
                                            new=listing.status)]
    events = _status_events(listing, previous_status, listing.status, at)
    # Price and surface/rooms events carry the observation's own time, so the rebuild from observations
    # produces exactly the same rows and never duplicates them.
    price = _price_event(listing, old_obs, new_obs, new_obs.scraped_at)
    if price:
        events.append(price)
    for name in LISTING_FIELDS:
        old, new = _text(before.get(name)), _text(getattr(listing, name))
        if old and new and old != new:
            events.append(ListingEvent(listing=listing, at=at, kind=Kind.ATTRIBUTE, field=name, old=old, new=new))
    if old_obs is not None:
        for name in OBSERVATION_FIELDS:
            old, new = _text(getattr(old_obs, name)), _text(getattr(new_obs, name))
            if old and new and old != new:
                events.append(ListingEvent(listing=listing, at=new_obs.scraped_at, kind=Kind.ATTRIBUTE, field=name,
                                           old=old, new=new))
    ListingEvent.objects.bulk_create(events)
    return events


def record_delisting(listings, at=None):
    """Status events for listings the absence rule just delisted (their previous status was active or reserved)."""
    at = at or timezone.now()
    ListingEvent.objects.bulk_create([
        ListingEvent(listing=listing, at=at, kind=Kind.STATUS, field="status",
                     old=ListingStatus.ACTIVE, new=ListingStatus.DELISTED)
        for listing in listings])


@dataclass
class LifecycleFacts:
    first_seen: object
    days_up: int
    price_cuts: int
    price_raises: int
    total_cut_pct: float | None     # first price to current, same currency; negative = cheaper than at first
    last_cut_at: object
    relists: int
    reserved_days: int


def lifecycle_facts(listing, now=None):
    """What the log says about one listing; None for a listing with no event yet."""
    now = now or timezone.now()
    events = list(listing.events.all())
    if not events:
        return None
    cuts = [e for e in events if e.kind == Kind.PRICE_CUT]
    raises = [e for e in events if e.kind == Kind.PRICE_RAISE]
    priced = [e for e in events if e.kind in (Kind.PRICE_CUT, Kind.PRICE_RAISE)]
    total = None
    if priced:
        currency = priced[-1].currency
        same = [e for e in priced if e.currency == currency]
        first, last = Decimal(same[0].old), Decimal(same[-1].new)
        total = round(float((last - first) / first * 100), 2) if first else None
    started = next((e.at for e in events if e.kind == Kind.FIRST_SEEN), events[0].at)
    reserved = timedelta()
    since = None
    for e in events:
        if e.kind == Kind.STATUS and e.new == ListingStatus.RESERVED:
            since = e.at
        elif e.kind == Kind.STATUS and since is not None:
            reserved += e.at - since
            since = None
    if since is not None:
        reserved += now - since
    return LifecycleFacts(
        first_seen=started, days_up=max(0, (now - started).days), price_cuts=len(cuts), price_raises=len(raises),
        total_cut_pct=total, last_cut_at=cuts[-1].at if cuts else None,
        relists=sum(e.kind == Kind.RELISTED for e in events), reserved_days=reserved.days)


def rebuild_from_observations(listings=None):
    """Append the events the observations prove and the log lacks (first seen, price moves, m2/rooms changes).
    Idempotent: an event already present is not added again. Returns how many were added."""
    from ..models import Listing

    qs = (listings if listings is not None else Listing.objects.all()).only("id", "first_seen")
    added = 0
    for listing in qs.iterator():
        obs = list(Observation.objects.filter(listing=listing).order_by("scraped_at", "id"))
        if not obs:
            continue
        wanted = [ListingEvent(listing=listing, at=listing.first_seen, kind=Kind.FIRST_SEEN, new="")]
        for old, new in zip(obs, obs[1:], strict=False):
            price = _price_event(listing, old, new, new.scraped_at)
            if price:
                wanted.append(price)
            for name in OBSERVATION_FIELDS:
                o, n = _text(getattr(old, name)), _text(getattr(new, name))
                if o and n and o != n:
                    wanted.append(ListingEvent(listing=listing, at=new.scraped_at, kind=Kind.ATTRIBUTE,
                                               field=name, old=o, new=n))
        have = {(e.kind, e.field, e.at, e.old, e.new)
                for e in ListingEvent.objects.filter(listing=listing)}
        have_first = any(k == Kind.FIRST_SEEN for k, *_ in have)
        fresh = []
        for event in wanted:
            if event.kind == Kind.FIRST_SEEN:
                if have_first:
                    continue
            elif (event.kind, event.field, event.at, event.old, event.new) in have:
                continue
            fresh.append(event)
        ListingEvent.objects.bulk_create(fresh)
        added += len(fresh)
    return added
