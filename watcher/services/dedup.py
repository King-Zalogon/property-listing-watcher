"""Cross-site duplicate detection (basic rule; dormant until a 2nd site exists).

Candidates match on stable physical attributes — normalized address block +
covered m2 (within tolerance) + property type + rooms. Price is NEVER a key
(the same unit is often listed at different prices). Matches create a *pending*
DuplicateFlag for human review; nothing is auto-resolved (kickstart §3.8, §5).
"""
from decimal import Decimal

from ..models import DuplicateFlag, Listing, ListingStatus

M2_TOLERANCE = Decimal("2.0")


from ..normalize import address_block_key


def _block_key(listing):
    # Prefer the stored canonical key; fall back to computing it (older rows).
    return listing.address_block_key or address_block_key(listing.address_block)


def find_duplicate_candidates():
    """Scan active listings across *different* sites and flag candidate pairs."""
    listings = list(
        Listing.objects.filter(status=ListingStatus.ACTIVE)
        .select_related("site")
        .prefetch_related("observations")
    )
    created = []
    for i, a in enumerate(listings):
        for b in listings[i + 1 :]:
            if a.site_id == b.site_id:
                continue  # cross-site only
            if not _looks_same(a, b):
                continue
            lo, hi = sorted((a, b), key=lambda x: x.id)
            _, was_created = DuplicateFlag.objects.get_or_create(
                listing_a=lo,
                listing_b=hi,
                defaults={
                    "match_reason": _reason(lo, hi),
                    "status": DuplicateFlag.Status.PENDING,
                },
            )
            if was_created:
                created.append((lo, hi))
    return created


def _looks_same(a, b):
    if a.property_type.lower() != b.property_type.lower():
        return False
    # Match on the canonical cross-platform address key; an empty key (e.g. a
    # site that exposes no street address) can never anchor a duplicate.
    key_a, key_b = _block_key(a), _block_key(b)
    if not key_a or key_a != key_b:
        return False
    oa = a.observations.first()
    ob = b.observations.first()
    if not oa or not ob:
        return False
    # Compare like-for-like surfaces only: a "total" figure on one site and a
    # "covered" figure on the other are not the same basis (cross-platform caveat).
    if oa.surface_kind and ob.surface_kind and oa.surface_kind != ob.surface_kind:
        return False
    if oa.match_m2 is None or ob.match_m2 is None:
        return False
    if abs(oa.match_m2 - ob.match_m2) > M2_TOLERANCE:
        return False
    if oa.rooms is not None and ob.rooms is not None and oa.rooms != ob.rooms:
        return False
    return True


def _reason(a, b):
    return (
        f"Same {a.property_type} at '{a.address_block}', similar m2 "
        f"({a.site.name} vs {b.site.name}; agencies "
        f"'{a.source_agency}' vs '{b.source_agency}'). Prices not compared."
    )
