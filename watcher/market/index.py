"""A private market index per barrio (Issue #234): weekly aggregates of the crawled sale stock.

Deterministic and offline: it reads only stored listings and observations.

* **Unit**: one Property (#232), so a flat published by three agencies counts once. A listing with no
  Property is its own unit.
* **Scope**: sale homes (departamento, PH, casa) in a canonical CABA barrio with a USD price and a
  surface. Segments are the barrio (all homes), barrio × kind and barrio × room band (``rooms:1``, ``rooms:2``,
  ``rooms:3``, ``rooms:4+``; units with no known room count are left out of the band rows).
* **Week**: Monday 00:00 to Sunday 24:00 (local time); figures are as of the end of the week.
* **USD/m²**: a unit's lowest asking USD/m² among its listings live at the week's end. The median and
  the quartiles are only given with at least ``MIN_N`` units; the counts are always given.
* **New**: units first seen in the week. **Removed**: units whose last listing left in the week
  (delisted after N misses; a relisted unit is not removed while another listing is live).
* **Price cut share**: live units whose price was ever cut (same currency) by the week's end.
* **Median cut**: among those units, the median move from the first price to the price at the week's end
  (percent, negative; the largest move among a unit's live listings). Needs ``MIN_N`` live units, like the share.
* **Days on market**: the Kaplan–Meier median over units that entered in the ``DOM_WINDOW_WEEKS``
  before the week's end. A unit still listed is *censored* at the week's end, not counted as sold,
  so a market where nothing sells doesn't look fast. None while fewer than half have left.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from statistics import median

from django.utils import timezone

MIN_N = 10
DOM_WINDOW_WEEKS = 26
HOMES = ("departamento", "ph", "casa")


@dataclass
class Unit:
    key: str
    barrio: str
    kind: str
    since: datetime                       # first listing's first appearance
    ended: datetime | None                # when the last listing left (None while any is live)
    listings: list                        # [(first_seen, last_seen, delisted, [(at, usd_m2, price, currency)])]
    rooms: int | None = None              # of the lead listing's latest observation


@dataclass
class Row:
    week_end: datetime
    barrio: str
    kind: str                             # "" = every home
    active: int
    usd_m2_median: float | None
    usd_m2_p25: float | None
    usd_m2_p75: float | None
    new: int
    removed: int
    cut_share: float | None
    dom_median_days: float | None
    cut_median_pct: float | None = None


def week_ends(weeks, now=None):
    """The ends (Sunday 24:00 local) of the last ``weeks`` complete weeks, oldest first."""
    now = timezone.localtime(now or timezone.now())
    monday = (now - timedelta(days=now.weekday())).date()
    end = timezone.make_aware(datetime.combine(monday, time.min))       # this week's start = last week's end
    return [end - timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]


def _quantile(values, q):
    values = sorted(values)
    pos = (len(values) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (pos - lo)


def km_median(durations):
    """Kaplan–Meier median from [(days, ended)]; None while the survival never drops to 0.5."""
    survival = 1.0
    for t in sorted({d for d, ended in durations if ended}):
        events = sum(1 for d, e in durations if e and d == t)
        at_risk = sum(1 for d, _ in durations if d >= t)
        survival *= 1 - events / at_risk
        if survival <= 0.5:
            return float(t)
    return None


def _live_at(listing, when):
    first_seen, last_seen, delisted, _ = listing
    return first_seen < when and (not delisted or last_seen >= when)


def _usd_m2_at(listing, when):
    """The latest observed USD/m² at ``when`` (None when not priced then)."""
    value = None
    for at, usd_m2, _, _ in listing[3]:
        if at >= when:
            break
        value = usd_m2
    return value


def _cut_before(listing, when):
    prev = None
    for at, _, price, currency in listing[3]:
        if at >= when:
            break
        if prev and price is not None and prev[1] == currency and price < prev[0]:
            return True
        if price is not None:
            prev = (price, currency)
    return False


def room_band(rooms):
    """'1' | '2' | '3' | '4+' for a known room count, else None."""
    if not rooms or rooms < 1:
        return None
    return "4+" if rooms >= 4 else str(rooms)


def _cut_pct_before(listing, when):
    """The move (percent, negative) from the first price to the last one before ``when``, in the first price's
    currency, when the price was cut; else None."""
    first = last = None
    for at, _, price, currency in listing[3]:
        if at >= when or price is None:
            continue
        if first is None:
            first = (price, currency)
        if currency == first[1]:
            last = price
    if first is None or last is None or not first[0] or last >= first[0] or not _cut_before(listing, when):
        return None
    return float((last - first[0]) / first[0] * 100)


def units():
    """Every in-scope unit with its listings' timelines (loaded in two queries)."""
    from ..geo.barrios import canonical_barrio
    from ..models import Listing, ListingStatus, Observation, Operation
    from ..valuation.features import kind_of

    listings = {}
    for li in Listing.objects.filter(operation_type=Operation.SALE).only(
            "id", "property_id", "property_type", "canonical_url", "address_block", "neighborhood",
            "first_seen", "last_seen", "status"):
        kind = kind_of(li)
        barrio = canonical_barrio(li.neighborhood)
        if kind in HOMES and barrio:
            listings[li.id] = (li, kind, barrio)
    points = defaultdict(list)
    rooms_of = {}
    for lid, at, native, currency, usd_eq, covered, total, rooms in (
            Observation.objects.filter(listing_id__in=listings).order_by("listing_id", "scraped_at", "id")
            .values_list("listing_id", "scraped_at", "native_price", "native_currency", "usd_equivalent",
                         "covered_m2", "total_m2", "rooms")):
        if rooms:
            rooms_of[lid] = rooms
        usd = native if currency == "USD" else usd_eq
        m2 = covered if covered is not None else total
        usd_m2 = float(usd / m2) if usd and m2 and m2 > 0 else None
        points[lid].append((at, usd_m2, native, currency))
    grouped = defaultdict(list)
    for lid, (li, kind, barrio) in listings.items():
        key = f"p{li.property_id}" if li.property_id else f"l{lid}"
        grouped[key].append((li, kind, barrio))
    out = []
    for key, members in grouped.items():
        lead = min(members, key=lambda m: m[0].first_seen)
        timelines = [(li.first_seen, li.last_seen, li.status == ListingStatus.DELISTED, points[li.id])
                     for li, _, _ in members]
        ended = None if any(not t[2] for t in timelines) else max(t[1] for t in timelines)
        out.append(Unit(key, lead[2], lead[1], lead[0].first_seen, ended, timelines,
                        next((rooms_of[li.id] for li, _, _ in sorted(members, key=lambda m: m[0].first_seen)
                              if li.id in rooms_of), None)))
    return out


def weekly(all_units, ends):
    """[Row] for each week end, per barrio ("" kind) and per barrio × kind."""
    rows = []
    for end in ends:
        start = end - timedelta(weeks=1)
        segments = defaultdict(list)
        for u in all_units:
            band = room_band(u.rooms)
            for seg in ((u.barrio, ""), (u.barrio, u.kind), *(((u.barrio, f"rooms:{band}"),) if band else ())):
                segments[seg].append(u)
        for (barrio, kind), members in sorted(segments.items()):
            live, prices, cut, cut_sizes = [], [], 0, []
            for u in members:
                at_end = [li for li in u.listings if _live_at(li, end)]
                if not at_end:
                    continue
                live.append(u)
                values = [v for v in (_usd_m2_at(li, end) for li in at_end) if v]
                if values:
                    prices.append(min(values))
                sizes = [s for s in (_cut_pct_before(li, end) for li in at_end) if s is not None]
                cut += bool(sizes) or any(_cut_before(li, end) for li in at_end)
                if sizes:
                    cut_sizes.append(min(sizes))
            new = sum(1 for u in members if start <= u.since < end)
            removed = sum(1 for u in members if u.ended is not None and start <= u.ended < end)
            window = end - timedelta(weeks=DOM_WINDOW_WEEKS)
            durations = [(((u.ended if u.ended is not None and u.ended < end else end) - u.since).days,
                          u.ended is not None and u.ended < end)
                         for u in members if window <= u.since < end]
            if not live and not new and not removed:
                continue
            enough = len(prices) >= MIN_N
            rows.append(Row(end, barrio, kind, len(live),
                            median(prices) if enough else None,
                            _quantile(prices, 0.25) if enough else None,
                            _quantile(prices, 0.75) if enough else None,
                            new, removed,
                            cut / len(live) if len(live) >= MIN_N else None,
                            km_median(durations) if len(durations) >= MIN_N else None,
                            median(cut_sizes) if len(live) >= MIN_N and cut_sizes else None))
    return rows


def rebuild(weeks=12, now=None):
    """Recompute the last ``weeks`` weeks and store them (idempotent: those weeks are replaced)."""
    from django.db import transaction

    from ..models import MarketIndex

    ends = week_ends(weeks, now)
    rows = weekly(units(), ends)
    with transaction.atomic():
        MarketIndex.objects.filter(week_end__in=ends).delete()
        MarketIndex.objects.bulk_create([MarketIndex(
            week_end=r.week_end, barrio=r.barrio, kind=r.kind, active=r.active,
            usd_m2_median=r.usd_m2_median, usd_m2_p25=r.usd_m2_p25, usd_m2_p75=r.usd_m2_p75,
            new=r.new, removed=r.removed, cut_share=r.cut_share, dom_median_days=r.dom_median_days,
            cut_median_pct=r.cut_median_pct)
            for r in rows], batch_size=500)
    return rows


def due(now=None):
    """True when the index was not rebuilt within ``MARKET_INDEX_EVERY_DAYS`` (0 = only by hand)."""
    from django.conf import settings

    from ..models import MarketIndex

    every = settings.WATCHER.get("MARKET_INDEX_EVERY_DAYS", 1)
    if every <= 0:
        return False
    latest = MarketIndex.objects.order_by("-computed_at").values_list("computed_at", flat=True).first()
    return latest is None or latest < (now or timezone.now()) - timedelta(days=every) + timedelta(hours=1)
