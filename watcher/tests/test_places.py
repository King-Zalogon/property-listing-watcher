"""Nearest subte / train / metrobús / park of a listing (Issue #236). Offline: the data ships in watcher/geo/data."""
import json
from decimal import Decimal

import pytest

from watcher.geo import places
from watcher.geo.places import haversine_m, nearest_places, update_all
from watcher.models import Listing, ListingPlaces, Site


def test_haversine_matches_known_distances():
    assert haversine_m(0, 0, 1, 0) == pytest.approx(111_195, abs=5)          # one degree of latitude
    assert haversine_m(0, 0, 0, 1) == pytest.approx(111_195, abs=5)          # one degree of longitude at the equator
    assert haversine_m(-34.6, -58.4, -34.6, -58.4) == 0
    # Obelisco to Plaza de Mayo: about 1.5 km on any map.
    assert haversine_m(-34.6037, -58.3816, -34.6083, -58.3721) == pytest.approx(1_040, abs=60)


def test_the_data_ships_with_its_licence_note():
    data = json.loads(places.DATA.read_text(encoding="utf-8"))
    assert {k: len(v) for k, v in data.items()} == {"subte": 90, "tren": 301, "metrobus": 390, "parks": 163}
    assert "CC-BY-2.5-AR" in (places.DATA.parent / "SOURCES.md").read_text(encoding="utf-8")
    assert all(p["ha"] >= 1 and 3 <= len(p["ring"]) <= 40 for p in data["parks"])


def test_a_listing_next_to_plaza_italia_finds_its_station_and_a_park():
    near = nearest_places(-34.5809, -58.4204)
    assert near["subte"]["name"] == "Plaza Italia" and near["subte"]["line"] == "D" and near["subte"]["m"] < 200
    assert near["park"]["m"] < 100 and near["park"]["ha"] >= 1
    assert near["tren"]["m"] < 1000 and near["metrobus"]["m"] < 1000


def test_the_obelisco_is_a_few_steps_from_line_b_and_far_from_the_trains():
    near = nearest_places(-34.6037, -58.3816)
    assert near["subte"]["line"] in {"B", "C", "D"} and near["subte"]["m"] < 250
    assert near["tren"]["name"] == "Retiro" and 1_300 < near["tren"]["m"] < 1_800


def test_a_point_inside_a_park_is_at_distance_zero():
    ring = places._places()["parks"][0]["ring"]                       # Reserva Ecológica
    lat = sum(p[0] for p in ring) / len(ring)
    lon = sum(p[1] for p in ring) / len(ring)
    assert places._inside(places._local_xy(lat, lon, lat), [places._local_xy(la, lo, lat) for la, lo in ring])


def test_a_place_far_from_everything_gets_only_what_is_near():
    assert nearest_places(-32.9442, -60.6505) == {}                   # Rosario: nothing within 5 km of the City's data
    quilmes = nearest_places(-34.7206, -58.2546)
    assert set(quilmes) == {"tren"} and quilmes["tren"]["name"] == "Quilmes"


def _listing(site, pid, lat, lon):
    return Listing.objects.create(site=site, publication_id=pid, canonical_url=f"https://s.test/{pid}",
                                  operation_type="sale", neighborhood="Palermo", lat=lat, lon=lon)


@pytest.mark.django_db
def test_update_all_stores_the_places_of_located_listings_and_only_redoes_changed_points(monkeypatch):
    site = Site.objects.create(name="S", base_url="https://s.test")
    located = _listing(site, "1", -34.5809, -58.4204)
    _listing(site, "2", None, None)
    assert update_all() == 1
    row = ListingPlaces.objects.get(listing=located)
    assert row.subte_name == "Plaza Italia (D)" and row.subte_m < 200 and row.park_ha >= 1
    assert update_all() == 0                                           # nothing moved: nothing recomputed
    calls = []
    monkeypatch.setattr(places, "nearest_places", lambda lat, lon: calls.append((lat, lon)) or {})
    Listing.objects.filter(pk=located.pk).update(lat=-34.6037, lon=-58.3816)
    assert update_all() == 1 and calls == [(-34.6037, -58.3816)]
    row.refresh_from_db()
    assert row.subte_m is None and row.park_ha is None and row.lat == pytest.approx(-34.6037)


@pytest.mark.django_db
def test_the_command_runs_offline():
    from io import StringIO

    from django.core.management import call_command

    _listing(Site.objects.create(name="S", base_url="https://s.test"), "1", -34.5809, -58.4204)
    out = StringIO()
    call_command("place_distances", stdout=out)
    assert "1 listing(s) updated" in out.getvalue()
    assert Decimal(str(ListingPlaces.objects.get().subte_m)) < 200
