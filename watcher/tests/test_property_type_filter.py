"""Property type filter with "-word" exclusions (Issue #143)."""
from decimal import Decimal

import pytest

from watcher.forms import SearchCriteriaForm
from watcher.models import Currency, Listing, Observation, Operation, Platform, SearchCriteria, Site
from watcher.services.matching import matches_for, property_type_allowed, split_type_filter


@pytest.mark.parametrize("entries, ptype, allowed", [
    ([], "Local", True),                                   # blank = any
    (["Departamento"], "departamento", True),              # case-insensitive, whole type
    (["Departamento"], "Departamento tipo casa", False),   # a plain entry is still an exact match
    (["departamento"], "Departamento", True),
    (["PH"], "ph", True),
    (["-Local"], "Departamento", True),                    # only exclusions: everything else passes
    (["-Local"], "Local", False),
    (["-Local"], "Local comercial", False),                # whole word inside a longer type
    (["-local"], "LOCAL", False),
    (["-Local"], "Localidad", True),                       # not a whole word
    (["-Fondo de comercio"], "Fondo de Comercio", False),  # phrase, any case
    (["-fondo de comercio"], "Fondo", True),
    (["-Cochera"], "Cochera", False),
    (["Departamento", "-Local"], "Departamento", True),    # allow-list and exclusion together
    (["Departamento", "-Departamento"], "Departamento", False),  # exclusion wins
    (["-Depósito"], "Deposito", False),                    # accent-insensitive
    (["-"], "Local", True),                                # a bare minus is ignored
    (["- Local"], "Local", False),                         # space after the minus is fine
    (["-Local", "-Terreno"], "Terreno", False),
    (["-Local", "-Terreno"], "Casa", True),
])
def test_property_type_allowed(entries, ptype, allowed):
    assert property_type_allowed(entries, ptype) is allowed


@pytest.mark.parametrize("entries, ptype, published, allowed", [
    (["Departamento"], "Departamento", "DEPTO", True),
    (["Depto"], "Departamento", "Departamento", True),             # an entry in another spelling
    (["Locales"], "Local", "Local", True),
    (["Monoambiente"], "Departamento", "Monoambiente", True),      # the site's own word still matches
    (["Monoambiente"], "Departamento", "Departamento", False),     # ... and does not widen to every flat
    (["Local comercial"], "Local", "Local comercial", True),
    (["Local comercial"], "Local", "Local", False),
    (["-Local comercial"], "Local", "Local Comercial", False),     # exclusions see the published words
    (["-Local comercial"], "Local", "Local", True),
    (["-Local"], "Local", "Locales", False),
])
def test_the_published_type_still_counts(entries, ptype, published, allowed):
    assert property_type_allowed(entries, ptype, published) is allowed


def test_split_type_filter():
    assert split_type_filter(["Departamento", " -Local ", "-", "", "-Fondo de Comercio"]) == (
        ["departamento"], ["local", "fondo de comercio"])
    assert split_type_filter(None) == ([], [])


@pytest.fixture
def site(db):
    return Site.objects.create(name="s", base_url="https://s", platform=Platform.OTHER)


def _listing(site, pid, ptype):
    listing = Listing.objects.create(site=site, publication_id=pid, canonical_url=f"https://s/p/{pid}",
                                     operation_type=Operation.SALE, property_type=ptype, neighborhood="Recoleta")
    Observation.objects.create(listing=listing, native_price=Decimal("70000"), native_currency=Currency.USD,
                               total_m2=Decimal("50"))
    return listing


def test_search_with_exclusions_matches_end_to_end(site):
    depto, ph, local, fondo = (_listing(site, "1", "Departamento"), _listing(site, "2", "PH"),
                               _listing(site, "3", "Local"), _listing(site, "4", "Fondo de comercio"))
    search = SearchCriteria(name="x", operation_type=Operation.SALE, price_currency=Currency.USD,
                            property_types=["-Local", "-Fondo de comercio"])
    assert {m.listing.id for m in matches_for(search)} == {depto.id, ph.id}
    search.property_types = ["Departamento", "-Local"]
    assert {m.listing.id for m in matches_for(search)} == {depto.id}
    assert local.id and fondo.id


def test_the_form_keeps_the_minus_signs(db):
    data = {"name": "n", "enabled": "on", "neighborhoods": "", "operation_type": Operation.SALE,
            "price_currency": Currency.USD, "property_types": "-Local, -Fondo de comercio, PH",
            "price_min": "", "price_max": "", "m2_min": "", "m2_max": "", "rooms_min": "", "rooms_max": ""}
    form = SearchCriteriaForm(data)
    assert form.is_valid(), form.errors
    criteria = SearchCriteria(name="n")
    form.apply(criteria)
    assert criteria.property_types == ["-Local", "-Fondo de comercio", "PH"]
