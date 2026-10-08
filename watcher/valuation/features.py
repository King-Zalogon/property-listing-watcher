"""From stored listings to model rows (Issue #233).

One training row per **Property** (a unit published by several agencies is one sale, not several):
its first listing, the asking price when it was first seen, and the unit facts from the latest
scrape (facts like expensas were extracted later than prices; they describe the unit either way).
Only sales priced in USD (or converted): rents are in pesos and drift with inflation, so they need
a model of their own.

Rows whose price per m² is implausible are left out of training (parse errors, a price per m²
of USD 50 or 50,000), as are units with no surface.
"""
import math
from dataclasses import dataclass, field
from datetime import datetime

from ..geo.barrios import canonical_barrio, fold

NUMERIC = ("log_m2", "rooms", "bathrooms", "age_years", "floor_level", "log_expensas_m2",
           "amenity_count", "months")
BOOLEAN = ("a_estrenar", "garage", "balcony", "terrace", "apto_credito")
CATEGORICAL = ("barrio", "property_type", "surface_kind", "disposition")
FEATURES = NUMERIC + BOOLEAN + CATEGORICAL

PLAUSIBLE_USD_M2 = (300, 15000)
EPOCH = datetime(2026, 1, 1)

_TYPES = (("monoambiente", "departamento"), ("depto", "departamento"), ("departamento", "departamento"),
          ("ph", "ph"), ("casa", "casa"), ("duplex", "casa"), ("local", "local"),
          ("oficina", "oficina"), ("cochera", "cochera"), ("garage", "cochera"),
          ("terreno", "terreno"), ("lote", "terreno"))


def property_kind(raw):
    words = fold(raw).split()
    return next((kind for word, kind in _TYPES if word in words), "otro")


def floor_level(raw):
    raw = (raw or "").upper()
    if raw == "PB":
        return 0
    if raw.startswith("SS") and raw[2:].isdigit():
        return -int(raw[2:])
    return int(raw) if raw.isdigit() else None


def _num(value):
    return float(value) if value is not None else math.nan


def _bool(value):
    return math.nan if value is None else float(bool(value))


def feature_dict(listing, obs, when):
    """The model's inputs for one listing: numbers (NaN when unknown) and category names."""
    m2 = obs.match_m2
    expensas = obs.expensas_ars
    return {
        "log_m2": math.log(float(m2)) if m2 else math.nan,
        "rooms": _num(obs.rooms), "bathrooms": _num(obs.bathrooms), "age_years": _num(obs.age_years),
        "floor_level": _num(floor_level(obs.floor)),
        "log_expensas_m2": math.log(float(expensas) / float(m2)) if expensas and m2 else math.nan,
        "amenity_count": float(len(obs.amenities)) if obs.amenities is not None else math.nan,
        "months": (when.replace(tzinfo=None) - EPOCH).days / 30.44,
        **{name: _bool(getattr(obs, name)) for name in BOOLEAN},
        "barrio": canonical_barrio(listing.neighborhood) or "",
        "property_type": property_kind(listing.property_type),
        "surface_kind": obs.surface_kind or "",
        "disposition": obs.disposition or "",
    }


@dataclass
class Row:
    key: str            # the Property ("p12") or, without one, the listing ("l34")
    when: datetime      # when the unit was first listed
    price: float        # USD asking price (0 for rows that are only predicted)
    features: dict = field(default_factory=dict)
    listing_id: int | None = None


def plausible(price, features):
    if not price or price <= 0 or math.isnan(features["log_m2"]):
        return False
    lo, hi = PLAUSIBLE_USD_M2
    return lo <= price / math.exp(features["log_m2"]) <= hi


def training_rows():
    """One Row per Property (or unlinked listing) with a plausible first USD asking price."""
    from django.db.models import Prefetch

    from ..models import Listing, Observation, Operation

    listings = (Listing.objects.filter(operation_type=Operation.SALE)
                .prefetch_related(Prefetch("observations", queryset=Observation.objects.order_by("scraped_at")))
                .order_by("first_seen", "id"))
    first = {}
    for li in listings:
        key = f"p{li.property_id}" if li.property_id else f"l{li.pk}"
        obs = list(li.observations.all())
        if obs and key not in first:
            first[key] = (li, obs)
    rows = []
    for key, (li, obs) in first.items():
        priced = next((o for o in obs if o.usd_price), None)
        if priced is None:
            continue
        features = feature_dict(li, obs[-1], li.first_seen)
        price = float(priced.usd_price)
        if plausible(price, features):
            rows.append(Row(key, li.first_seen, price, features, li.pk))
    return rows


def scoring_rows():
    """A Row for every live sale listing with a surface: the units to estimate now."""
    from django.db.models import Prefetch
    from django.utils import timezone

    from ..models import Listing, ListingStatus, Observation, Operation

    now = timezone.now()
    listings = (Listing.objects.filter(operation_type=Operation.SALE,
                                       status__in=(ListingStatus.ACTIVE, ListingStatus.RESERVED))
                .prefetch_related(Prefetch("observations", queryset=Observation.objects.order_by("-scraped_at"))))
    rows = []
    for li in listings:
        latest = next(iter(li.observations.all()), None)
        if latest is None or not latest.match_m2:
            continue
        key = f"p{li.property_id}" if li.property_id else f"l{li.pk}"
        price = float(latest.usd_price) if latest.usd_price else 0.0
        rows.append(Row(key, now, price, feature_dict(li, latest, now), li.pk))
    return rows
