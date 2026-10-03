"""Cross-site duplicate detection (basic rule; dormant until a 2nd site exists).

Candidates match on stable physical attributes — normalized address block +
covered m2 (within tolerance) + property type + rooms. Two *exact* house numbers
that differ (Issue #44) rule a pair out even inside the same 100-block. Price is
NEVER a key (the same unit is often listed at different prices). Matches create a *pending*
DuplicateFlag for human review; nothing is auto-resolved (kickstart §3.8, §5).
"""
from decimal import Decimal

from django.utils import timezone

from ..models import DuplicateFlag, Listing, ListingStatus
from ..normalize import address_block_key, exact_house_number, key_has_house_block

M2_TOLERANCE = Decimal("2.0")


def _block_key(listing):
    # Prefer the stored canonical key; fall back to computing it (older rows).
    return listing.address_block_key or address_block_key(listing.address_block)


def _is_degenerate_key(key):
    """A key that cannot place a listing on one block, so must never anchor a match.

    Empty, or containing no alphabetic character (e.g. a legacy '0' produced by
    the pre-Prompt-#21 normalizer, which collapsed every date-named street to
    that single value), or a street with no house-number block ('vega', a stale
    key from the comma-inverted "VEGA, NICETO, CNEL. al 5800" bug, Issue #43):
    a street name alone matches every listing on the street. Enforced
    independently of the normalizer so even a stale stored key can't cause a
    false duplicate. Two unknowns are not sameness. A trailing number that is
    the year of a "<month> de <year>" street name ('15 de noviembre de 1889') is
    not a block either (Issue #65; see normalize.key_has_house_block).
    """
    if not key or not any(c.isalpha() for c in key):
        return True
    return not key_has_house_block(key)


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
    # Match on the canonical cross-platform address key. A degenerate key on
    # EITHER side (empty, street-less like a legacy '0', or number-less like
    # 'vega') can never anchor a duplicate -- decline to compare rather than
    # guess (Prompt #21, Issue #43).
    key_a, key_b = _block_key(a), _block_key(b)
    if _is_degenerate_key(key_a) or _is_degenerate_key(key_b) or key_a != key_b:
        return False
    # Same 100-block, but if BOTH sides give a precise door number (not a round
    # "...00" block approximation) and they differ, they are different buildings
    # ("Victorica al 3136" vs "Victorica 3140", Issue #44). If either side is
    # approximate or missing, fall back to the block-level comparison.
    num_a, num_b = exact_house_number(a.address_block), exact_house_number(b.address_block)
    if num_a is not None and num_b is not None and num_a != num_b:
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


def reject_stale_pending_flags():
    """Auto-reject PENDING flags the current rule no longer considers duplicates.

    A dedup pass only ever *creates* flags; a fixed key computation (Prompt #21)
    doesn't retroactively remove flags a prior buggy rule raised. This resolves
    those: any pending pair that `_looks_same` now rejects is marked REJECTED
    (the same "Not a duplicate" outcome the user's own review would produce), so
    understood-and-fixed false positives leave the review queue automatically.
    Genuine still-matching pairs are left PENDING — human review is preserved.
    Returns the list of rejected flags.
    """
    rejected = []
    now = timezone.now()
    for flag in (DuplicateFlag.objects
                 .filter(status=DuplicateFlag.Status.PENDING)
                 .select_related("listing_a", "listing_b")):
        if not _looks_same(flag.listing_a, flag.listing_b):
            flag.status = DuplicateFlag.Status.REJECTED
            flag.user_decision_at = now
            flag.save(update_fields=["status", "user_decision_at"])
            rejected.append(flag)
    return rejected


def _reason(a, b):
    return (
        f"Same {a.property_type} at '{a.address_block}', similar m2 "
        f"({a.site.name} vs {b.site.name}; agencies "
        f"'{a.source_agency}' vs '{b.source_agency}'). Prices not compared."
    )
