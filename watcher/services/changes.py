"""Price-change and delisting detection.

Price changes are diffed on the NATIVE amount only (a moving FX rate is not a
price change). Delisting is gated on a fully successful enumeration and only
fires after N consecutive misses (kickstart §5, M1 Change #5).
"""
from dataclasses import dataclass
from decimal import Decimal

from ..models import ListingStatus


@dataclass
class PriceChange:
    listing_id: int
    old_price: Decimal
    new_price: Decimal
    currency: str
    delta: Decimal
    pct: Decimal | None

    @property
    def direction(self):
        return "up" if self.delta > 0 else "down"


def detect_price_change(listing, recent=None):
    """Compare the two most recent observations on their native amount.

    ``recent``: those observations newest-first, when the caller already has
    them (the Matches page prefetches them for every listing at once)."""
    obs = list(recent if recent is not None else listing.observations.all()[:2])
    if len(obs) < 2:
        return None
    new, old = obs[0], obs[1]
    if new.native_price is None or old.native_price is None:
        return None
    # A currency switch is not a price move; skip it.
    if new.native_currency != old.native_currency:
        return None
    if new.native_price == old.native_price:
        return None
    delta = new.native_price - old.native_price
    pct = (delta / old.native_price * 100) if old.native_price else None
    return PriceChange(
        listing_id=listing.id,
        old_price=old.native_price,
        new_price=new.native_price,
        currency=new.native_currency,
        delta=delta,
        pct=pct,
    )


def apply_delisting(site, seen_ids, threshold):
    """Reset misses for seen listings; increment for missing; delist at threshold.

    Call ONLY after a complete enumeration. Returns the newly-delisted listings.
    """
    newly_delisted = []
    # Both active and reserved listings are "present on site"; either is delisted
    # by sustained absence (a reserved listing that vanishes is gone too).
    present = [ListingStatus.ACTIVE, ListingStatus.RESERVED]
    for listing in site.listings.filter(status__in=present):
        if listing.publication_id in seen_ids:
            if listing.consecutive_misses:
                listing.consecutive_misses = 0
                listing.save(update_fields=["consecutive_misses"])
            continue
        listing.consecutive_misses += 1
        if listing.consecutive_misses >= threshold:
            listing.status = ListingStatus.DELISTED
            newly_delisted.append(listing)
        listing.save(update_fields=["consecutive_misses", "status"])
    return newly_delisted
