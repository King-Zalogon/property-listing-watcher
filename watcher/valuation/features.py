"""From stored listings to model rows (Issue #233).

One training row per **Property** (a unit published by several agencies is one sale, not several):
its first listing, the asking price when it was first seen, and the unit facts from the latest
scrape (facts like expensas were extracted later than prices; they describe the unit either way).
Only sales priced in USD (or converted): rents are in pesos and drift with inflation, so they need
a model of their own.

Rows whose price per m² is implausible are left out of training (parse errors, a price per m²
of USD 50 or 50,000), as are units with no surface.

Scope (owner data, 2026-10-09: the first real backtest missed the gate): only homes (departamento,
PH, casa) with a known location. Shops, offices, garages and land price on other terms, and a unit
with no location can't be valued from its size alone. The location is the official CABA barrio,
or the place's own name outside CABA ("~olivos"), so a Vicente López flat isn't priced as if it
were in any CABA barrio; ``zone`` (CABA / outside) is the coarse fallback for rare places.
"""
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from ..geo.barrios import QUALIFIERS, canonical_barrio, fold

NUMERIC = ("log_m2", "rooms", "bathrooms", "age_years", "floor_level", "log_expensas_m2",
           "amenity_count", "months", "lat", "lon")
BOOLEAN = ("a_estrenar", "garage", "balcony", "terrace", "apto_credito")
CATEGORICAL = ("location", "zone", "property_type", "surface_kind", "disposition")
RESIDENTIAL = ("departamento", "ph", "casa")
FEATURES = NUMERIC + BOOLEAN + CATEGORICAL

PLAUSIBLE_USD_M2 = (300, 15000)
EPOCH = datetime(2026, 1, 1)

_TYPES = (("monoambiente", "departamento"), ("depto", "departamento"), ("departamento", "departamento"),
          ("dpto", "departamento"), ("apartamento", "departamento"), ("semipiso", "departamento"),
          ("piso", "departamento"), ("loft", "departamento"), ("triplex", "departamento"),
          ("chalet", "casa"),
          ("ph", "ph"), ("casa", "casa"), ("duplex", "casa"), ("local", "local"),
          ("oficina", "oficina"), ("cochera", "cochera"), ("garage", "cochera"),
          ("terreno", "terreno"), ("lote", "terreno"))


_KINDS = {word for word, _ in _TYPES}


def _singular(word):
    """Departamentos -> departamento, PHs -> ph, Locales -> local (agencies use both)."""
    if word.endswith("es") and word[:-2] in _KINDS:
        return word[:-2]
    return word[:-1] if word.endswith("s") and word[:-1] in _KINDS else word


def property_kind(raw):
    words = {_singular(w) for w in fold(raw).split()}
    return next((kind for word, kind in _TYPES if word in words), "otro")


def kind_of(listing):
    """The listing's kind from its published type; when the site publishes none, from the words of
    its link ("/propiedad/departamento-en-venta-...") or its title-like address. 960 of the owner's
    units had no type at all (2026-10-09)."""
    kind = property_kind(listing.property_type)
    if kind != "otro" or (listing.property_type or "").strip():
        return kind
    for text in (re.sub(r"[^a-z0-9]+", " ", (getattr(listing, "canonical_url", "") or "").lower()),
                 getattr(listing, "address_block", "") or ""):
        kind = property_kind(text)
        if kind != "otro":
            return kind
    return "otro"


def location_of(neighborhood):
    """(location, zone): the CABA barrio, or "~<place>" outside CABA; zone "caba" / "outside" / ""."""
    barrio = canonical_barrio(neighborhood)
    if barrio:
        return barrio, "caba"
    # The first comma part that names a place ("Olivos, Vicente López" -> olivos); a bare
    # "Capital Federal" or "GBA" says nothing about where, so the unit has no location.
    place = next((p for p in (fold(part) for part in (neighborhood or "").split(",")) if p and p not in QUALIFIERS), "")
    return ("~" + place, "outside") if place else ("", "")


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
        # Where in the barrio (Issue #224): a block in Belgrano R is not one in Bajo Belgrano.
        "lat": _num(getattr(listing, "lat", None)), "lon": _num(getattr(listing, "lon", None)),
        **{name: _bool(getattr(obs, name)) for name in BOOLEAN},
        **dict(zip(("location", "zone"), location_of(listing.neighborhood), strict=True)),
        "property_type": kind_of(listing),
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
    site: str = ""      # for diagnostics only: never a feature (the estimate is the market's, not the agency's)

    @property
    def in_scope(self):
        return self.features["property_type"] in RESIDENTIAL and bool(self.features["location"])


def plausible(price, features):
    if not price or price <= 0 or math.isnan(features["log_m2"]):
        return False
    lo, hi = PLAUSIBLE_USD_M2
    return lo <= price / math.exp(features["log_m2"]) <= hi


@dataclass
class Exclusions:
    """Why units were left out of training, with what ``--diagnose`` needs to fix the causes."""
    reasons: Counter = field(default_factory=Counter)
    other_types: Counter = field(default_factory=Counter)      # raw property types read as "otro"
    by_site: dict = field(default_factory=dict)                # reason -> Counter(site)
    implausible: dict = field(default_factory=dict)            # site -> [(listing id, address, USD, m², basis)]

    def implausible_by_site(self):
        return sorted(self.implausible.items(), key=lambda kv: -len(kv[1]))


def training_rows(excluded=None):
    """One Row per Property (or unlinked listing) with a plausible first USD asking price.
    ``excluded`` (an Exclusions), when given, records the units left out and why."""
    excluded = excluded if excluded is not None else Exclusions()
    from django.db.models import Prefetch

    from ..models import Listing, Observation, Operation

    listings = (Listing.objects.filter(operation_type=Operation.SALE).select_related("site")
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
            excluded.reasons["no USD price"] += 1
            continue
        features = feature_dict(li, obs[-1], li.first_seen)
        price = float(priced.usd_price)
        row = Row(key, li.first_seen, price, features, li.pk, li.site.name)
        if features["property_type"] not in RESIDENTIAL:
            excluded.reasons[f"not a home ({features['property_type']})"] += 1
            if features["property_type"] == "otro":
                excluded.other_types[li.property_type.strip() or "(empty)"] += 1
                if not li.property_type.strip():
                    excluded.by_site.setdefault("no property type", Counter())[li.site.name] += 1
        elif not features["location"]:
            excluded.reasons["no location"] += 1
            excluded.by_site.setdefault("no location", Counter())[li.site.name] += 1
        elif math.isnan(features["log_m2"]):
            excluded.reasons["no surface"] += 1
            excluded.by_site.setdefault("no surface", Counter())[li.site.name] += 1
        elif not plausible(price, features):
            excluded.reasons["implausible USD/m²"] += 1
            excluded.implausible.setdefault(li.site.name, []).append(
                (li.pk, li.address_block, price, round(math.exp(features["log_m2"]), 1), features["surface_kind"]))
        else:
            rows.append(row)
    return rows


def scoring_rows():
    """A Row for every live sale listing with a surface: the units to estimate now."""
    from django.db.models import Prefetch
    from django.utils import timezone

    from ..models import Listing, ListingStatus, Observation, Operation

    now = timezone.now()
    listings = (Listing.objects.filter(operation_type=Operation.SALE,
                                       status__in=(ListingStatus.ACTIVE, ListingStatus.RESERVED))
                .select_related("site")
                .prefetch_related(Prefetch("observations", queryset=Observation.objects.order_by("-scraped_at"))))
    rows = []
    for li in listings:
        latest = next(iter(li.observations.all()), None)
        if latest is None or not latest.match_m2:
            continue
        key = f"p{li.property_id}" if li.property_id else f"l{li.pk}"
        price = float(latest.usd_price) if latest.usd_price else 0.0
        row = Row(key, now, price, feature_dict(li, latest, now), li.pk, li.site.name)
        if row.in_scope:
            rows.append(row)
    return rows
