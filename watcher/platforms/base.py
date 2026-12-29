"""Adapter interface shared by all platform adapters.

One interface, many implementations (kickstart §4). ``parse_cards`` is a pure
function over HTML so it can be unit-tested fully offline against saved
fixtures; ``crawl`` adds the network walk and reports whether enumeration
completed (the gate for delisting, M1 Change #5).
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol


class SiteLike(Protocol):
    """Read-only site identity used at the adapter boundary."""

    @property
    def base_url(self) -> str: ...


@dataclass
class ParsedListing:
    publication_id: str
    canonical_url: str
    operation_type: str
    property_type: str
    neighborhood: str
    address_block: str
    native_price: Decimal | None
    native_currency: str
    covered_m2: Decimal | None
    total_m2: Decimal | None
    rooms: int | None
    surface_kind: str = "unknown"
    # Pixel shared-listings network: the agency actually publishing the listing,
    # which may differ from the site owner. Empty -> default to the site owner.
    source_agency: str = ""
    # "available" | "sold" | "reserved" — sold/reserved are not active matches.
    availability: str = "available"
    # Normalized optional facts only. Source descriptions are deliberately not
    # retained; these keys record the origin of each successfully parsed fact.
    expensas_ars: Decimal | None = None
    age_years: int | None = None
    a_estrenar: bool | None = None
    garage: bool | None = None
    balcony: bool | None = None
    terrace: bool | None = None
    floor: str = ""
    disposition: str = ""
    orientation: str = ""
    apto_credito: bool | None = None
    amenities: list[str] | None = None
    bathrooms: int | None = None
    main_photo_url: str = ""
    # The type as the site wrote it; ``canonical.canonicalize`` fills it when it maps ``property_type``.
    property_type_published: str = ""
    attribute_sources: dict[str, str] = field(default_factory=dict)

    def has_core_fields(self) -> bool:
        """Minimum needed to treat the card as a real, non-broken listing."""
        return bool(self.publication_id and self.canonical_url and self.operation_type)


@dataclass
class CrawlResult:
    listings: list[ParsedListing] = field(default_factory=list)
    complete: bool = False  # True only if enumeration reached the end cleanly
    pages_fetched: int = 0
    note: str = ""
    # Structural breakage: HTTP 200 + substantial body but no parseable cards
    # (kickstart §6). Distinct from `complete=False`, which can be a transient
    # network failure mid-walk and must NOT pause the site or trigger delisting.
    anomaly: bool = False
    timed_out: bool = False


class Adapter(ABC):
    platform = ""

    def __init__(self, site: SiteLike, client: object) -> None:
        self.site = site
        self.client = client

    @abstractmethod
    def parse_cards(self, html: str) -> list[ParsedListing]:
        """Pure: HTML -> list[ParsedListing]. No network."""

    @abstractmethod
    def crawl(self) -> CrawlResult:
        """Walk the site and return a CrawlResult."""
