"""How each agency usually behaves on price (Issue #235): from the listing event log (#244), offline.

For every agency (``Listing.source_agency``) with at least ``MIN_LISTINGS`` listings that have been up for at least
``MATURE_DAYS``: the share that was ever cut, and, among the cut ones, the median days from first seen to the first
cut and the median total move (first price to current, same currency). The medians need ``MIN_CUT`` cut listings.
Facts about what the agency did, not a prediction of what it will accept.
"""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from statistics import median

from django.utils import timezone

from ..models import Listing, ListingEvent

MIN_LISTINGS = 10
MIN_CUT = 5
MATURE_DAYS = 14


def agency_behavior(now=None):
    """[{agency, listings, cut_share, first_cut_days_median, total_move_pct_median}] sorted by agency."""
    now = now or timezone.now()
    cutoff = now - timedelta(days=MATURE_DAYS)
    listings = {pk: (agency, first_seen) for pk, agency, first_seen in
                Listing.objects.exclude(source_agency="").filter(first_seen__lte=cutoff)
                .values_list("pk", "source_agency", "first_seen")}
    moves = defaultdict(list)
    for e in (ListingEvent.objects.filter(listing_id__in=listings.keys(),
                                          kind__in=[ListingEvent.Kind.PRICE_CUT, ListingEvent.Kind.PRICE_RAISE])
              .order_by("at", "id")):
        moves[e.listing_id].append(e)
    per_agency = defaultdict(lambda: {"n": 0, "cut": 0, "first_cut_days": [], "total_pct": []})
    for pk, (agency, first_seen) in listings.items():
        a = per_agency[agency]
        a["n"] += 1
        events = moves.get(pk, [])
        cuts = [e for e in events if e.kind == ListingEvent.Kind.PRICE_CUT]
        if not cuts:
            continue
        a["cut"] += 1
        a["first_cut_days"].append(max(0, (cuts[0].at - first_seen).days))
        currency = events[-1].currency
        same = [e for e in events if e.currency == currency]
        start, end = Decimal(same[0].old), Decimal(same[-1].new)
        if start:
            a["total_pct"].append(float((end - start) / start * 100))
    rows = []
    for agency in sorted(per_agency):
        a = per_agency[agency]
        if a["n"] < MIN_LISTINGS:
            continue
        enough = a["cut"] >= MIN_CUT
        rows.append({
            "agency": agency, "listings": a["n"], "cut_share": round(a["cut"] / a["n"], 3),
            "first_cut_days_median": float(median(a["first_cut_days"])) if enough else None,
            "total_move_pct_median": round(median(a["total_pct"]), 2) if enough and a["total_pct"] else None,
        })
    return rows
