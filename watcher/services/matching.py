"""Filter listings against SearchCriteria.

USD is the comparison currency. ARS listings are compared on their converted
USD value (computed + stored at ingest), and flagged approximate. The v1 45k
floor is honored via ``price_min`` (kickstart §5).
"""
from dataclasses import dataclass

from ..models import Currency, Listing, ListingStatus, SearchCriteria
from .changes import detect_price_change


@dataclass
class Match:
    listing: Listing
    observation: object
    usd_price: object
    converted: bool  # True -> show "price converted (approx.)"
    is_new: bool = False           # first observation -> new since last run
    price_change: object = None    # PriceChange or None (UI-only delta)
    status: str = ""               # active / reserved (reserved is labeled)


def exclusion_reason(criteria, listing, obs):
    """Return the first rule a listing fails, or None if it matches.

    Used both for matching (None == match) and for the validate_matches tally.
    """
    if criteria.operation_type and listing.operation_type != criteria.operation_type:
        return "operation"

    if criteria.neighborhoods and listing.neighborhood not in criteria.neighborhoods:
        return "neighborhood"

    if criteria.property_types:
        wanted = {t.lower() for t in criteria.property_types}
        if listing.property_type.lower() not in wanted:
            return "property_type"

    # Price (compared in USD). Missing/zero price -> not a match for v1.
    if criteria.price_min is not None or criteria.price_max is not None:
        usd = obs.usd_price
        if usd is None:
            return "price_missing"
        if criteria.price_min is not None and usd < criteria.price_min:
            return "price_floor"
        if criteria.price_max is not None and usd > criteria.price_max:
            return "price_cap"

    # Covered m2 (falls back to total built when covered is absent).
    if criteria.m2_min is not None or criteria.m2_max is not None:
        m2 = obs.match_m2
        if m2 is None:
            return "m2_missing"
        if criteria.m2_min is not None and m2 < criteria.m2_min:
            return "m2_min"
        if criteria.m2_max is not None and m2 > criteria.m2_max:
            return "m2_max"

    if criteria.rooms_min is not None or criteria.rooms_max is not None:
        if obs.rooms is None:
            return "rooms_missing"
        if criteria.rooms_min is not None and obs.rooms < criteria.rooms_min:
            return "rooms_min"
        if criteria.rooms_max is not None and obs.rooms > criteria.rooms_max:
            return "rooms_max"

    return None


def _passes(criteria, listing, obs):
    return exclusion_reason(criteria, listing, obs) is None


def matches_for(criteria):
    """Return Match objects for active listings satisfying the criteria."""
    # Reserved listings are included (labeled) — a reservation can fall through,
    # so a reserved-but-matching property is still an opportunity for the user.
    qs = (
        Listing.objects.filter(
            status__in=[ListingStatus.ACTIVE, ListingStatus.RESERVED]
        )
        .select_related("site")
        .prefetch_related("observations")
    )
    results = []
    for listing in qs:
        obs = listing.observations.first()  # newest (model Meta ordering)
        if obs and _passes(criteria, listing, obs):
            results.append(
                Match(
                    listing=listing,
                    observation=obs,
                    usd_price=obs.usd_price,
                    converted=bool(obs.converted),
                    is_new=listing.observations.count() == 1,
                    price_change=detect_price_change(listing),
                    status=listing.status,
                )
            )
    results.sort(key=lambda m: (m.usd_price is None, m.usd_price or 0))
    return results


def all_matches():
    """Matches across every enabled criteria, de-duplicated by listing."""
    seen = set()
    out = []
    for criteria in SearchCriteria.objects.filter(enabled=True):
        for m in matches_for(criteria):
            if m.listing.id not in seen:
                seen.add(m.listing.id)
                out.append(m)
    return out
