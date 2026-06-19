"""Cross-site duplicate detection (now meaningful with two sites)."""
from decimal import Decimal

import pytest

from watcher.models import (
    Currency,
    DuplicateFlag,
    Listing,
    Observation,
    Operation,
    Platform,
    Site,
)
from watcher.services.dedup import find_duplicate_candidates


@pytest.fixture
def two_sites(db):
    hakim = Site.objects.create(name="Hakim", base_url="https://h", platform=Platform.TOKKO)
    mandia = Site.objects.create(name="Mandia", base_url="https://m", platform=Platform.PIXEL)
    return hakim, mandia


def _listing(site, pid, *, addr="Av San Martin 4978", ptype="Departamento", agency=""):
    return Listing.objects.create(
        site=site, publication_id=pid, canonical_url=f"{site.base_url}/{pid}",
        operation_type=Operation.SALE, property_type=ptype,
        neighborhood="Villa Urquiza", address_block=addr, source_agency=agency or site.name,
    )


def _obs(listing, *, price, m2, kind="total", rooms=3):
    Observation.objects.create(
        listing=listing, native_price=Decimal(price), native_currency=Currency.USD,
        total_m2=Decimal(m2), surface_kind=kind, rooms=rooms,
    )


def test_same_property_across_sites_flagged_once(two_sites):
    hakim, mandia = two_sites
    a = _listing(hakim, "1", agency="Hakim")
    _obs(a, price="80000", m2="47")
    b = _listing(mandia, "2", agency="Otra Inmobiliaria")  # different agency
    _obs(b, price="85000", m2="48")  # different price, within m2 tolerance
    created = find_duplicate_candidates()
    assert len(created) == 1
    flags = DuplicateFlag.objects.all()
    assert flags.count() == 1
    assert flags.first().status == DuplicateFlag.Status.PENDING


def test_idempotent_no_duplicate_flags(two_sites):
    hakim, mandia = two_sites
    _obs(_listing(hakim, "1"), price="80000", m2="47")
    _obs(_listing(mandia, "2"), price="85000", m2="48")
    find_duplicate_candidates()
    find_duplicate_candidates()  # second pass must not create a second flag
    assert DuplicateFlag.objects.count() == 1


def test_distinct_properties_not_flagged(two_sites):
    hakim, mandia = two_sites
    _obs(_listing(hakim, "1", addr="Calle A 100"), price="80000", m2="47")
    _obs(_listing(mandia, "2", addr="Calle B 900"), price="80000", m2="47")
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


def test_mismatched_surface_basis_not_flagged(two_sites):
    # Same address/size but one is "total" and the other "covered" -> not comparable.
    hakim, mandia = two_sites
    _obs(_listing(hakim, "1"), price="80000", m2="47", kind="total")
    _obs(_listing(mandia, "2"), price="80000", m2="47", kind="covered")
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


def test_same_site_pair_not_flagged(two_sites):
    hakim, _ = two_sites
    _obs(_listing(hakim, "1"), price="80000", m2="47")
    _obs(_listing(hakim, "2"), price="80000", m2="47")
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0
