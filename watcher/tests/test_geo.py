"""Canonical barrios and the street-block gazetteer (Issue #224)."""
from types import SimpleNamespace

import pytest

from watcher.geo.barrios import OFFICIAL_BARRIOS, canonical_barrio, same_barrio
from watcher.geo.gazetteer import Gazetteer, build, evaluate, infer_all, street_block, vote_of
from watcher.models import Listing, Operation, SearchCriteria, Site
from watcher.normalize import address_block_key
from watcher.services.matching import exclusion_reason


def test_the_48_official_barrios():
    assert len(OFFICIAL_BARRIOS) == 48 == len(set(OFFICIAL_BARRIOS))
    for name in OFFICIAL_BARRIOS:
        assert canonical_barrio(name) == name


@pytest.mark.parametrize("raw, barrio", [
    ("Nunez", "Núñez"), ("NUÑEZ", "Núñez"), ("Montserrat", "Monserrat"),
    ("Velez Sarsfield", "Vélez Sarsfield"), ("Villa Devoto, Capital Federal", "Villa Devoto"),
    ("Urquiza R, Villa Urquiza", "Villa Urquiza"), ("Belgrano R", "Belgrano"),
    ("Palermo Soho", "Palermo"), ("Barrio Norte", "Recoleta"), ("Paternal", "La Paternal"),
    ("Capital Federal, Coghlan", "Coghlan"),
])
def test_canonical_barrio_maps_variants(raw, barrio):
    assert canonical_barrio(raw) == barrio


@pytest.mark.parametrize("raw", ["", None, "Vicente López", "Olivos", "Capital Federal", "Congreso"])
def test_names_that_are_no_single_caba_barrio_stay_unmapped(raw):
    assert canonical_barrio(raw) is None


def test_same_barrio():
    assert same_barrio("Nuñez", "Núñez")
    assert same_barrio("Palermo Hollywood", "Palermo")
    assert not same_barrio("Belgrano", "Coghlan")
    assert same_barrio("Olivos", "olivos")          # outside CABA: same text
    assert not same_barrio("", "")


def _li(address, published=""):
    return SimpleNamespace(address_block=address, address_block_key=address_block_key(address),
                           neighborhood_published=published, neighborhood=published, pk=0, site=None)


def test_street_block_needs_a_house_number():
    assert street_block("Av. Giribone 2397") == ("giribone", 2300)
    assert street_block("Giribone") is None
    assert street_block("") is None


def test_vote_of_marks_places_outside_caba():
    assert vote_of("Nunez") == "Núñez"
    assert vote_of("Vicente López").startswith("~")
    assert vote_of("") is None


def test_a_decided_block_gives_its_barrio():
    gaz = build([_li("Monroe 5120", "Villa Urquiza"), _li("Monroe 5180", "Villa Urquiza R")])
    found = gaz.infer(street_block("Monroe al 5100"))
    assert found.barrio == "Villa Urquiza" and found.how == "block"


def test_one_vote_is_not_enough():
    gaz = build([_li("Monroe 5120", "Villa Urquiza")])
    assert gaz.infer(street_block("Monroe 5100")) is None


def test_a_split_block_stays_unknown():
    # A street that is a barrio boundary: both sides vote.
    gaz = build([_li("Triunvirato 3900", "Villa Ortúzar"), _li("Triunvirato 3950", "Villa Urquiza"),
                 _li("Triunvirato 3970", "Villa Urquiza")])
    assert gaz.infer(street_block("Triunvirato 3910")) is None


def test_between_two_agreeing_blocks():
    gaz = build([_li("Bauness 2100", "Villa Urquiza"), _li("Bauness 2150", "Villa Urquiza"),
                 _li("Bauness 2400", "Villa Urquiza"), _li("Bauness 2450", "Villa Urquiza")])
    found = gaz.infer(street_block("Bauness 2250"))
    assert found.barrio == "Villa Urquiza" and found.how == "between"


def test_never_extrapolates_past_the_last_known_block():
    gaz = build([_li("Bauness 2100", "Villa Urquiza"), _li("Bauness 2150", "Villa Urquiza")])
    assert gaz.infer(street_block("Bauness 2300")) is None


def test_neighbours_that_disagree_or_are_far_give_nothing():
    gaz = build([_li("Bauness 2100", "Villa Urquiza"), _li("Bauness 2150", "Villa Urquiza"),
                 _li("Bauness 2400", "Parque Chas"), _li("Bauness 2450", "Parque Chas")])
    assert gaz.infer(street_block("Bauness 2250")) is None
    far = Gazetteer([(("bauness", 1000), "Villa Urquiza")] * 2 + [(("bauness", 2400), "Villa Urquiza")] * 2)
    assert far.infer(("bauness", 1800)) is None


def test_a_place_outside_caba_blocks_the_inference():
    # "Rivadavia 1200" exists in CABA and in several GBA towns.
    gaz = build([_li("Rivadavia 1210", "Balvanera"), _li("Rivadavia 1250", "Balvanera"),
                 _li("Rivadavia 1260", "Olivos")])
    assert gaz.infer(street_block("Rivadavia 1230")) is None
    only_gba = build([_li("Maipú 1200", "Vicente López"), _li("Maipú 1250", "Vicente López")])
    assert only_gba.infer(street_block("Maipú 1230")) is None


def test_evaluate_leaves_each_listing_out():
    listings = [_li("Monroe 5120", "Villa Urquiza"), _li("Monroe 5180", "Villa Urquiza"),
                _li("Monroe 5190", "Villa Urquiza"), _li("Cabildo 3200", "Núñez")]
    correct, wrong, unknown, errors = evaluate(listings)
    # Each Monroe listing still has two others on its block; Cabildo has nothing left.
    assert (correct, wrong, unknown, errors) == (3, 0, 1, [])


@pytest.mark.django_db
def test_infer_all_fills_marks_and_clears():
    site = Site.objects.create(name="S", base_url="https://s.example", platform="tokko")

    def make(pub, address, published=""):
        return Listing.objects.create(
            site=site, publication_id=pub, canonical_url=f"https://s.example/p/{pub}",
            operation_type=Operation.SALE, address_block=address,
            address_block_key=address_block_key(address), neighborhood=canonical_barrio(published) or published,
            neighborhood_published=published, neighborhood_source="published" if published else "")

    make("1", "Monroe 5120", "Villa Urquiza")
    make("2", "Monroe 5180", "Urquiza R")
    unknown = make("3", "Monroe al 5100")
    nowhere = make("4", "Cabildo 3200")
    assert infer_all() == {"inferred": 1, "cleared": 0, "unchanged": 1}
    unknown.refresh_from_db()
    assert (unknown.neighborhood, unknown.neighborhood_source) == ("Villa Urquiza", "inferred")
    nowhere.refresh_from_db()
    assert (nowhere.neighborhood, nowhere.neighborhood_source) == ("", "")
    # The votes go away (the agencies took the listings down and relisted without a barrio).
    Listing.objects.filter(publication_id__in=["1", "2"]).update(neighborhood_published="", neighborhood="",
                                                                  neighborhood_source="")
    assert infer_all()["cleared"] == 1
    unknown.refresh_from_db()
    assert (unknown.neighborhood, unknown.neighborhood_source) == ("", "")


def test_matching_compares_barrios_canonically():
    criteria = SearchCriteria(name="x", neighborhoods=["Nunez", "Palermo"])
    obs = SimpleNamespace()

    def reason(hood):
        listing = SimpleNamespace(operation_type=Operation.SALE, neighborhood=hood, property_type="")
        return exclusion_reason(criteria, listing, obs)

    assert reason("Núñez") != "neighborhood"
    assert reason("Palermo Soho") != "neighborhood"
    assert reason("Belgrano") == "neighborhood"
    assert reason("") == "neighborhood"


@pytest.mark.django_db
def test_ingest_keeps_the_published_text_and_uses_the_official_name():
    from watcher.platforms.base import ParsedListing
    from watcher.services.ingest import _upsert_listing

    site = Site.objects.create(name="S", base_url="https://s.example", platform="tokko")

    def pl(hood):
        return ParsedListing(publication_id="1", canonical_url="https://s.example/p/1",
                             operation_type=Operation.SALE, property_type="Departamento",
                             neighborhood=hood, address_block="Monroe 5120", native_price=None,
                             native_currency="", covered_m2=None, total_m2=None, rooms=None)

    listing, created, _ = _upsert_listing(site, pl("Nunez"))
    assert (listing.neighborhood, listing.neighborhood_published, listing.neighborhood_source) == (
        "Núñez", "Nunez", "published")
    # Inferred later, then the site starts publishing one: the published barrio wins.
    Listing.objects.filter(pk=listing.pk).update(neighborhood="Belgrano", neighborhood_published="",
                                                 neighborhood_source="inferred")
    listing, _, _ = _upsert_listing(site, pl("Olivos"))
    assert (listing.neighborhood, listing.neighborhood_source) == ("Olivos", "published")
    # A scrape with no barrio keeps what is there.
    listing, _, _ = _upsert_listing(site, pl(""))
    assert (listing.neighborhood, listing.neighborhood_published) == ("Olivos", "Olivos")
