"""The normalize step between the adapters and the quality checks (Issue #448).

Adapters report what a site publishes; sites spell the same fact in different ways. This is the one
place where a ``ParsedListing`` is brought to the shared vocabulary, so matching, duplicate
detection, the market index and the filters all compare like with like. Pure: no network, no database.

It only rewrites a value whose meaning is certain, and never repairs one: a price of zero or less, or
a listing with no type, reaches the quality checks exactly as the adapter read it.
"""
from decimal import Decimal

from ..models import Operation, SurfaceKind
from ..normalize import canonical_property_type, is_studio
from .base import ParsedListing

# No sale is asked below this in either currency: "USD 1" is how sites write "consultar".
PLACEHOLDER_SALE_PRICE = Decimal("1000")


def _spaces(text):
    return " ".join(text.split()) if isinstance(text, str) else text


def canonicalize(pl: ParsedListing) -> ParsedListing:
    """Normalize ``pl`` in place and return it. Running it twice changes nothing."""
    for name in ("neighborhood", "address_block", "source_agency", "property_type"):
        setattr(pl, name, _spaces(getattr(pl, name)))
    if isinstance(pl.property_type, str):
        pl.property_type_published = getattr(pl, "property_type_published", "") or pl.property_type[:120]
        pl.property_type = canonical_property_type(pl.property_type)

    price = pl.native_price
    if (pl.operation_type == Operation.SALE and isinstance(price, Decimal) and price.is_finite()
            and 0 < price < PLACEHOLDER_SALE_PRICE):
        pl.native_price, pl.native_currency = None, ""

    # Zero means "not published" here, and a zero covered surface would hide a real total one.
    for name in ("covered_m2", "total_m2", "rooms", "bathrooms"):
        if getattr(pl, name, None) == 0:
            setattr(pl, name, None)
    if pl.covered_m2 is None and pl.total_m2 is None:
        pl.surface_kind = SurfaceKind.UNKNOWN if pl.surface_kind in SurfaceKind.values else pl.surface_kind
    elif pl.covered_m2 is None and pl.surface_kind == SurfaceKind.COVERED:
        pl.surface_kind = SurfaceKind.TOTAL
    if pl.rooms is None and is_studio(pl.property_type_published):
        pl.rooms = 1
    return pl
