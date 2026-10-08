"""How long a unit has really been on the market (Issue #232, part 3).

Agencies relist a unit under a new id to look fresh, and the same flat often appears on one
site weeks before another. Once listings are grouped into a Property, its first appearance on
any site is the true start; a live listing whose Property had a listing that *ended before it
began* is a relist.
"""
from collections import defaultdict

from ..models import Listing, ListingStatus
from .compare import OVERLAP_TOLERANCE


def market_facts():
    """{live listing id: (market_since, relisted)} for every listing that has a Property."""
    rows = list(Listing.objects.filter(property__isnull=False)
                .values("id", "property_id", "first_seen", "last_seen", "status"))
    by_property = defaultdict(list)
    for row in rows:
        by_property[row["property_id"]].append(row)
    facts = {}
    for members in by_property.values():
        since = min(m["first_seen"] for m in members)
        for m in members:
            if m["status"] == ListingStatus.DELISTED:
                continue
            relisted = any(o["status"] == ListingStatus.DELISTED
                           and o["last_seen"] <= m["first_seen"] + OVERLAP_TOLERANCE
                           for o in members if o is not m)
            facts[m["id"]] = (since, relisted)
    return facts
