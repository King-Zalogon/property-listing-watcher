"""Coordinates from Georef (Issue #224), with a fake client: nothing leaves the machine."""
import json
from decimal import Decimal
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.core.management import call_command

from watcher.geo import geocode
from watcher.geo.barrios import COMUNA, OFFICIAL_BARRIOS
from watcher.management.commands.geocode_listings import geocode_pending
from watcher.models import Geocode, Listing, Observation, Operation, Site
from watcher.normalize import address_block_key

FIXTURES = Path(__file__).parent / "fixtures" / "georef"


def payload(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeClient:
    """Answers by the fixture mapped to each requested address; records every URL."""

    def __init__(self, answers, status=200):
        self.answers, self.status, self.urls = answers, status, []

    def get(self, url):
        self.urls.append(url)
        if isinstance(self.status, Exception):
            raise self.status
        name = next((f for addr, f in self.answers.items() if addr in url), "not_found.json")
        return SimpleNamespace(status_code=self.status, text=(FIXTURES / name).read_text(encoding="utf-8"))


def _li(address, hood=""):
    return SimpleNamespace(address_block=address, address_block_key=address_block_key(address), neighborhood=hood)


def test_every_barrio_has_its_comuna():
    assert set(COMUNA) == set(OFFICIAL_BARRIOS)
    assert sorted(set(COMUNA.values())) == list(range(1, 16))


def test_query_for_a_caba_barrio_uses_the_exact_door():
    key, params = geocode.query_for(_li("Monroe 5150 3°B", "Villa Urquiza"))
    assert key == "02|c12|monroe 5150"
    assert params["provincia"] == "02" and params["direccion"] == "monroe 5150"


def test_query_for_a_rounded_address_uses_the_block():
    key, params = geocode.query_for(_li("Monroe al 5100", "Villa Urquiza"))
    assert params["direccion"] == "monroe 5100"


def test_query_for_a_place_outside_caba_searches_that_place():
    key, params = geocode.query_for(_li("Maipú 2100", "Olivos, Vicente López"))
    assert key == "06|Olivos|maipu 2100"
    assert params["provincia"] == "06" and params["localidad_censal"] == "Olivos"


def test_no_house_number_no_query():
    assert geocode.query_for(_li("Monroe", "Villa Urquiza")) is None
    assert geocode.query_for(_li("", "Palermo")) is None


def test_judge_a_single_match_in_the_right_comuna():
    status, lat, lon, matched, area = geocode.judge(payload("monroe_5150_caba.json"), _li("Monroe 5150", "Villa Urquiza"))
    assert (status, lat, lon, area) == ("ok", -34.5761, -58.4889, "Comuna 12")
    assert matched.startswith("MONROE 5150")


def test_judge_rejects_another_comuna_than_the_published_barrio():
    # Georef says Comuna 12; the agency says Palermo (Comuna 14): one of them is wrong, so no point.
    status, *_ = geocode.judge(payload("monroe_5150_caba.json"), _li("Monroe 5150", "Palermo"))
    assert status == "mismatch"


def test_judge_ambiguous_and_not_found():
    assert geocode.judge(payload("two_places.json"), _li("San Martín 1200"))[0] == "ambiguous"
    assert geocode.judge(payload("not_found.json"), _li("Calle Falsa 123"))[0] == "not_found"
    no_point = {"direcciones": [{"departamento": {"nombre": "Comuna 1"}, "ubicacion": {"lat": None, "lon": None}}]}
    assert geocode.judge(no_point, _li("Calle Falsa 123"))[0] == "not_found"


def test_judge_outside_caba_needs_no_comuna():
    assert geocode.judge(payload("olivos.json"), _li("Maipú 2100", "Olivos"))[0] == "ok"


# -- the database side ---------------------------------------------------------------------------

@pytest.fixture
def site(db):
    return Site.objects.create(name="S", base_url="https://s.example", platform="tokko")


def _listing(site, pid, address, hood="Villa Urquiza"):
    return Listing.objects.create(site=site, publication_id=pid, canonical_url=f"https://s.example/{pid}",
                                  operation_type=Operation.SALE, property_type="Departamento",
                                  neighborhood=hood, address_block=address,
                                  address_block_key=address_block_key(address))


def test_one_lookup_per_address_cached_and_applied(site):
    a = _listing(site, "1", "Monroe 5150")
    b = _listing(site, "2", "MONROE 5150 2°A")          # another agency, same door
    _listing(site, "3", "Calle Falsa 123")
    client = FakeClient({"monroe+5150": "monroe_5150_caba.json"})
    asked, counts = geocode_pending(client=client)
    assert asked == 2 and counts == {"ok": 1, "not_found": 1}
    assert len(client.urls) == 2 and all(u.startswith(geocode.API) for u in client.urls)
    assert geocode.apply_geocodes() == 2
    for li in (a, b):
        li.refresh_from_db()
        assert (li.lat, li.lon) == (-34.5761, -58.4889)
    # Nothing is asked twice.
    assert geocode_pending(client=FakeClient({})) == (0, {})


def test_errors_are_retried_and_never_located(site):
    _listing(site, "1", "Monroe 5150")
    assert geocode_pending(client=FakeClient({}, status=OSError("timeout")))[1] == {"error": 1}
    assert Geocode.objects.get().status == "error"
    assert geocode_pending(client=FakeClient({}, status=503))[1] == {"error": 1}
    assert geocode_pending(client=FakeClient({"monroe+5150": "monroe_5150_caba.json"}))[1] == {"ok": 1}


def test_a_mismatch_is_cached_but_never_applied(site):
    li = _listing(site, "1", "Monroe 5150", hood="Palermo")
    geocode_pending(client=FakeClient({"monroe+5150": "monroe_5150_caba.json"}))
    assert Geocode.objects.get().status == "mismatch"
    geocode.apply_geocodes()
    li.refresh_from_db()
    assert li.lat is None


def test_coordinates_no_longer_trusted_are_cleared(site):
    li = _listing(site, "1", "Monroe 5150")
    geocode_pending(client=FakeClient({"monroe+5150": "monroe_5150_caba.json"}))
    geocode.apply_geocodes()
    Geocode.objects.update(status="mismatch")
    assert geocode.apply_geocodes() == 1
    li.refresh_from_db()
    assert li.lat is None


def test_limit_and_live_listings_first(site):
    old = _listing(site, "1", "Monroe 5150")
    Listing.objects.filter(pk=old.pk).update(status="delisted")
    _listing(site, "2", "Calle Falsa 123")
    client = FakeClient({})
    assert geocode_pending(1, client=client)[0] == 1
    assert "direccion=falsa+123" in client.urls[0]          # the street type ("calle") is dropped by the key


def test_command_dry_run_counts_without_fetching(site):
    _listing(site, "1", "Monroe 5150")
    out = StringIO()
    call_command("geocode_listings", "--dry-run", stdout=out)
    assert "addresses to look up: 1" in out.getvalue()
    assert not Geocode.objects.exists()


def test_cycle_geocodes_a_few_after_the_crawl(site, settings, monkeypatch):
    settings.WATCHER = {**settings.WATCHER, "GEOCODE_PER_CYCLE": 7, "REQUEST_DELAY_SECONDS": 0}
    seen = {}

    def fake_pending(limit=None, **kw):
        seen["limit"] = limit
        return 3, {"ok": 2, "not_found": 1}

    monkeypatch.setattr("watcher.management.commands.geocode_listings.geocode_pending", fake_pending)
    monkeypatch.setattr("watcher.management.commands.cycle.call_command", lambda *a, **k: None)
    out = StringIO()
    call_command("cycle", "--no-cloud", stdout=out)
    assert seen["limit"] == 7
    assert "== geocode" in out.getvalue() and "3 address(es) looked up (not_found 1, ok 2)" in out.getvalue()


def test_coordinates_are_valuation_features(site):
    from watcher.valuation.features import feature_dict

    li = _listing(site, "1", "Monroe 5150")
    Listing.objects.filter(pk=li.pk).update(lat=-34.5761, lon=-58.4889)
    li.refresh_from_db()
    obs = Observation.objects.create(listing=li, native_price=Decimal("90000"), native_currency="USD",
                                     covered_m2=Decimal("50"), surface_kind="covered")
    f = feature_dict(li, obs, li.first_seen)
    assert (f["lat"], f["lon"]) == (-34.5761, -58.4889)


def test_robots_disallow_stops_the_run_instead_of_caching_errors(site):
    from watcher.fetch.fetcher import RobotsDisallowed

    _listing(site, "1", "Monroe 5150")
    _listing(site, "2", "Calle Falsa 123")
    with pytest.raises(RobotsDisallowed):
        geocode_pending(client=FakeClient({}, status=RobotsDisallowed("https://apis.datos.gob.ar/georef")))
    assert not Geocode.objects.exists()
