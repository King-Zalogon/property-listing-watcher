"""Comparison vectors for a pair of listings (Issue #232).

Each listing is reduced to a ``Record`` of the facts that identify a physical
unit: property type, address block, exact door number, surface (with its
basis), rooms, USD price and publishing agency. ``compare`` turns a pair into one
*level* per feature; ``None`` means "no evidence" (a missing value never counts
for or against a match, the Fellegi-Sunter convention).

Blocking and the hard rules live here too, because they encode lessons from real
false positives and must hold whatever the probabilistic weights say:

* the address block key must be equal and non-degenerate (Prompt #21, Issues
  #43 and #65: a street with no number, a legacy "0" key, a "<month> de <year>"
  street);
* two *exact* door numbers that differ are different buildings (Issue #44), and two
  listings that both name a floor/unit and disagree are different flats;
* a site doesn't publish the same unit twice *at the same time*: two listings of one
  site are only compared as a **relist** (one ended before the other began, within
  ``RELIST_WINDOW``), which is how agencies reset a listing's age.
"""
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from ..normalize import (
    _fold_accents,
    address_block_key,
    exact_house_number,
    key_has_house_block,
)

# A listing that reappears within this window after the previous one ended is a relist candidate.
RELIST_WINDOW = timedelta(days=180)
# Crawls are a few hours apart: a new id seen this soon before the old one's last sighting
# still counts as "after" it.
OVERLAP_TOLERANCE = timedelta(days=2)


@dataclass(frozen=True)
class Record:
    listing_id: int
    site_id: int
    property_type: str
    block_key: str
    door: int | None          # exact door number; None for "al 4900"-style blocks
    m2: Decimal | None        # the surface the site gives (covered, else total)
    m2_kind: str              # covered | total | land | unknown | ""
    rooms: int | None
    usd: Decimal | None
    agency: str
    first_seen: datetime | None = None
    last_seen: datetime | None = None
    live: bool = True         # active or reserved; False = delisted
    floor: str = ""           # "PB", "5"... from the address or the listing's floor attribute
    unit: str = ""            # the unit letter/number on that floor ("D" in "5ºD")


# What follows the house number: "5ºD", "PB B", "- 2° C", "1°3", "3 piso A".
_UNIT_RE = re.compile(
    r"(?:^|[\s,-])(?:(?P<pb>p\.?\s?b\.?|planta\s+baja)|(?P<floor>\d{1,2})\s*(?:[º°o]|piso)\.?)"
    r"\s*-?\s*(?P<unit>[a-z](?![a-z])|\d{1,2}(?!\d))?", re.IGNORECASE)


def unit_of(address, floor_attr=""):
    """(floor, unit) a listing names, "" when it doesn't. Read from the text after the house
    number ("Av. San Martin 7433 5ºD" -> ("5", "D"); "Victorica al 3136 PB B" -> ("PB", "B")),
    else the floor attribute extracted from the page (#231)."""
    tokens = (address or "").replace(",", " ").split()
    idx = max((i for i, t in enumerate(tokens) if t.isdigit() and 3 <= len(t) <= 5), default=None)
    rest = " ".join(tokens[idx + 1:]) if idx is not None else ""
    m = _UNIT_RE.search(" " + rest) if rest else None
    if m:
        floor = "PB" if m.group("pb") else str(int(m.group("floor")))
        return floor, (m.group("unit") or "").upper()
    return (floor_attr or "").strip().upper(), ""


def _norm(text):
    return " ".join(_fold_accents(text or "").lower().split())


def record_for(listing):
    """Build a Record from a Listing (its latest observation gives the figures).

    Expects ``observations`` prefetched (ordered newest first, as Meta says).
    """
    obs = next(iter(listing.observations.all()), None)
    key = listing.address_block_key or address_block_key(listing.address_block)
    return Record(
        listing_id=listing.pk,
        site_id=listing.site_id,
        property_type=_norm(listing.property_type),
        block_key=key or "",
        door=exact_house_number(listing.address_block),
        m2=obs.match_m2 if obs else None,
        m2_kind=(obs.surface_kind if obs else "") or "",
        rooms=obs.rooms if obs else None,
        usd=obs.usd_price if obs else None,
        agency=_norm(listing.source_agency),
        first_seen=listing.first_seen,
        last_seen=listing.last_seen,
        live=listing.status != "delisted",
        **dict(zip(("floor", "unit"), unit_of(listing.address_block, (obs.floor if obs else "") or ""),
                   strict=True)),
    )


def is_degenerate_key(key):
    """A key that cannot place a listing on one block, so must never anchor a match.

    Empty, no alphabetic character (a legacy '0' from the pre-Prompt-#21
    normalizer), or a street with no house-number block ('vega', Issue #43; a
    "<month> de <year>" street name, Issue #65). Two unknowns are not sameness.
    """
    if not key or not any(c.isalpha() for c in key):
        return True
    return not key_has_house_block(key)


def overlapping(a, b):
    """Both were published at the same time (beyond the crawl-interval tolerance)."""
    if a.live and b.live:
        return True
    if None in (a.first_seen, a.last_seen, b.first_seen, b.last_seen):
        return True
    earlier, later = (a, b) if a.first_seen <= b.first_seen else (b, a)
    return later.first_seen + OVERLAP_TOLERANCE < earlier.last_seen


def relist_gap(a, b):
    """For a pair that didn't overlap: how long after the earlier one ended the later one began."""
    earlier, later = (a, b) if a.first_seen <= b.first_seen else (b, a)
    return later.first_seen - earlier.last_seen


def is_relist(a, b):
    return not overlapping(a, b)


def candidate(a, b):
    """True when the pair may be the same unit and is worth scoring (blocking + hard rules)."""
    if not (a.live or b.live):
        return False
    if is_relist(a, b):
        if relist_gap(a, b) > RELIST_WINDOW:
            return False
    elif a.site_id == b.site_id:
        return False                   # one site, at the same time: two units
    if a.property_type != b.property_type:
        return False
    if is_degenerate_key(a.block_key) or is_degenerate_key(b.block_key) or a.block_key != b.block_key:
        return False
    # Same 100-block, but two precise door numbers that differ are different buildings
    # ("Victorica al 3136" vs "Victorica 3140", Issue #44), and two listings that both name
    # a floor/unit and disagree are different flats ("7433 5ºD" vs "7433 8ºD").
    return not (different_doors(a, b) or unit_level(a, b) == "diff")


def different_doors(a, b):
    return a.door is not None and b.door is not None and a.door != b.door


def _relative_gap(x, y):
    return abs(x - y) / max(x, y)


def door_level(a, b):
    return "exact" if a.door is not None and a.door == b.door else "block"


def m2_level(a, b):
    if a.m2 is None or b.m2 is None or a.m2 <= 0 or b.m2 <= 0:
        return None
    ka, kb = a.m2_kind or "unknown", b.m2_kind or "unknown"
    if ka == kb or "unknown" in (ka, kb):
        gap = _relative_gap(a.m2, b.m2)
        if gap <= Decimal("0.01"):
            return "le1"
        if gap <= Decimal("0.03"):
            return "le3"
        if gap <= Decimal("0.06"):
            return "le6"
        return "gt6"
    # Different bases are not comparable figures (Prompt #21), but they can still
    # contradict each other: covered can't exceed total, and land is another thing.
    if {ka, kb} == {"covered", "total"}:
        covered, total = (a.m2, b.m2) if ka == "covered" else (b.m2, a.m2)
        if total * Decimal("0.70") <= covered <= total * Decimal("1.02"):
            return "basis_ok"
    return "basis_bad"


def rooms_level(a, b):
    if a.rooms is None or b.rooms is None:
        return None
    if a.rooms == b.rooms:
        return "eq"
    # Off by one is what "ambientes" on one site and "dormitorios" on the other look like
    # (a 2-ambiente flat has 1 bedroom): weak evidence, unlike a bigger gap (owner data, 2026-10-08).
    return "diff1" if abs(a.rooms - b.rooms) == 1 else "diff2"


def unit_level(a, b):
    """Floor and unit, when both listings name them: a different floor or unit is a different flat."""
    if not a.floor or not b.floor:
        return None
    if a.floor != b.floor:
        return "diff"
    if a.unit and b.unit:
        return "same" if a.unit == b.unit else "diff"
    return None


def price_level(a, b):
    if a.usd is None or b.usd is None or a.usd <= 0 or b.usd <= 0:
        return None
    gap = _relative_gap(a.usd, b.usd)
    if gap <= Decimal("0.01"):
        return "le1"
    if gap <= Decimal("0.05"):
        return "le5"
    if gap <= Decimal("0.12"):
        return "le12"
    return "gt12"


def agency_level(a, b):
    if not a.agency or not b.agency:
        return None
    return "same" if a.agency == b.agency else "diff"


COMPARISONS = {
    "door": door_level,
    "m2": m2_level,
    "rooms": rooms_level,
    "price": price_level,
    "agency": agency_level,
    "unit": unit_level,
}


def compare(a, b):
    """The comparison vector: {feature: level or None}."""
    return {name: fn(a, b) for name, fn in COMPARISONS.items()}
