"""Valuation model (Issue #233): conformal intervals, temporal backtest, gate, storage."""
import math
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.utils import timezone

from watcher.models import Listing, ListingValuation, Observation, Operation, Site, SurfaceKind, ValuationRun
from watcher.valuation import model, synthetic
from watcher.valuation.features import Row, feature_dict, floor_level, plausible, property_kind, training_rows
from watcher.valuation.service import run_valuation


def test_conformal_quantile():
    scores = list(range(1, 10))                      # n = 9, alpha 0.2 -> ceil(10 * 0.8) = 8th smallest
    assert model.conformal_quantile(scores, 0.2) == 8
    assert model.conformal_quantile([1, 2], 0.2) == math.inf   # too few to promise 80%


def test_backtest_on_the_synthetic_market_meets_the_gate():
    """The committed backtest artifact (docs/valuation/MODEL_CARD.md): 80% intervals cover
    75-85% of later prices, and the error stays near the market's own noise (12%)."""
    rows = synthetic.rows()
    m = model.backtest(rows)
    assert 900 <= m.n <= 960 and len(m.folds) == 4      # early folds skip barrios with < 15 units
    assert 0.75 <= m.coverage <= 0.85
    assert m.mape < 0.15
    assert m.passes(rows=len(rows))


def test_backtest_only_tests_on_the_future():
    rows = synthetic.rows(n=300)
    for f in model.backtest(rows, folds=2).folds:
        assert f["from"] <= f["to"]
    ordered = model.time_order(rows)
    assert all(a.when <= b.when for a, b in zip(ordered, ordered[1:], strict=False))


def test_more_noise_widens_the_interval_not_the_promise():
    quiet, noisy = (model.backtest(synthetic.rows(noise=s)) for s in (0.06, 0.25))
    assert noisy.median_width > 2 * quiet.median_width
    for m in (quiet, noisy):
        assert 0.72 <= m.coverage <= 0.88


def test_gate_rejects_a_bad_model():
    bad = model.Metrics(n=500, mape=0.35, coverage=0.80)
    assert not bad.passes(rows=1000)
    assert not model.Metrics(n=500, mape=0.1, coverage=0.6).passes(rows=1000)
    assert not model.Metrics(n=500, mape=0.1, coverage=0.8).passes(rows=50)


def test_flags_need_a_calibrated_interval_but_not_the_estimate_accuracy():
    """Option B (2026-10-14): MAPE 23% with 80% coverage shows flags only; a miscalibrated interval never."""
    m = model.Metrics(n=500, mape=0.23, coverage=0.79)
    assert not m.passes(rows=1000) and m.passes_flags(rows=1000)
    assert not model.Metrics(n=500, mape=0.23, coverage=0.65).passes_flags(rows=1000)
    assert not m.passes_flags(rows=100)


def test_out_of_fold_never_estimates_a_unit_with_its_own_price():
    rows = synthetic.rows(n=400)
    target = rows[0]
    # A wildly wrong price on the unit itself must not move its own estimate.
    honest = model.out_of_fold(rows, [target])[target.listing_id][0]
    lying = [Row(r.key, r.when, r.price * (10 if r is target else 1), r.features, r.listing_id)
             for r in rows]
    assert model.out_of_fold(lying, [target])[target.listing_id][0] == pytest.approx(honest)


@pytest.mark.parametrize("raw, level", [("PB", 0), ("SS2", -2), ("7", 7), ("", None), ("alto", None)])
def test_floor_level(raw, level):
    assert floor_level(raw) == level


@pytest.mark.parametrize("raw, kind", [("Departamento", "departamento"), ("Monoambiente", "departamento"),
                                       ("Semipiso", "departamento"), ("Dpto.", "departamento"),
                                       ("PH", "ph"), ("Casa", "casa"), ("Cochera", "cochera"),
                                       ("Lote", "terreno"), ("Galpón", "otro")])
def test_property_kind(raw, kind):
    assert property_kind(raw) == kind


# -- the database side ---------------------------------------------------------------------------

@pytest.fixture
def market(db):
    """The synthetic market stored as listings, with one implausible price and one rent."""
    site = Site.objects.create(name="S", base_url="https://s.example", platform="tokko")
    # Midnight: the model counts whole days since EPOCH, so at another hour other rows change day and the
    # same data backtests anywhere from 75.2% to 80.5% coverage, on the edge of the gate (Issue #448).
    now = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
    listings, observations = [], []
    for r in synthetic.rows(n=800):
        m2 = Decimal(str(round(math.exp(r.features["log_m2"]), 1)))
        listings.append(Listing(site=site, publication_id=r.key, canonical_url=f"https://s.example/{r.key}",
                                operation_type=Operation.SALE, property_type=r.features["property_type"],
                                neighborhood=r.features["location"], first_seen=now - timedelta(days=400) + (r.when - synthetic.EPOCH)))
        observations.append((round(r.price), m2, r))
    Listing.objects.bulk_create(listings)
    Observation.objects.bulk_create([
        Observation(listing=li, native_price=Decimal(price), native_currency="USD", covered_m2=m2,
                    surface_kind=SurfaceKind.COVERED, rooms=int(r.features["rooms"]),
                    floor=str(int(r.features["floor_level"])),
                    age_years=None if math.isnan(r.features["age_years"]) else int(r.features["age_years"]),
                    garage=None if math.isnan(r.features["garage"]) else bool(r.features["garage"]))
        for li, (price, m2, r) in zip(Listing.objects.order_by("id"), observations, strict=True)])
    odd = Listing.objects.create(site=site, publication_id="odd", canonical_url="https://s.example/odd",
                                 operation_type=Operation.SALE, property_type="Departamento", neighborhood="Palermo")
    Observation.objects.create(listing=odd, native_price=Decimal("1500"), native_currency="USD",
                               covered_m2=Decimal("50"), surface_kind=SurfaceKind.COVERED)
    rent = Listing.objects.create(site=site, publication_id="rent", canonical_url="https://s.example/rent",
                                  operation_type=Operation.RENT, neighborhood="Palermo")
    Observation.objects.create(listing=rent, native_price=Decimal("900"), native_currency="USD",
                               covered_m2=Decimal("50"), surface_kind=SurfaceKind.COVERED)
    return site


def test_training_rows_one_per_unit_sales_only_plausible(market):
    rows = training_rows()
    assert len(rows) == 800                                  # the rent and the USD 30/m² flat are out
    assert len({r.key for r in rows}) == 800
    li = Listing.objects.get(publication_id="s0")
    f = feature_dict(li, li.observations.get(), li.first_seen)
    assert f["location"] in synthetic.BARRIO_USD_M2 and f["zone"] == "caba" and f["property_type"] in synthetic.TYPES
    assert not plausible(1500, {"log_m2": math.log(50)})


def test_value_listings_stores_estimates_and_reports_the_gate(market):
    call_command("value_listings", "--folds", "3")
    run = ValuationRun.objects.latest()
    assert run.rows == 800 and run.passed, run.note
    assert 0.7 <= run.metrics["coverage"] <= 0.9
    v = ListingValuation.objects.get(listing__publication_id="s1")
    assert v.low_usd < v.estimate_usd < v.high_usd
    # Every live sale listing with a surface gets one, the implausible one too (it is not
    # trained on, but it is estimated: that is how it will stand out); the rent doesn't.
    assert ListingValuation.objects.count() == 801
    assert not ListingValuation.objects.filter(listing__publication_id="rent").exists()


def test_too_little_data_is_never_shown(db):
    run, estimates = run_valuation()
    assert not run.passed and "need" in run.note and estimates == {}


# -- scope and diagnostics (owner data, 2026-10-09) ----------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("Nuñez", ("Núñez", "caba")), ("Villa Devoto, Capital Federal", ("Villa Devoto", "caba")),
    ("Olivos, Vicente López", ("~olivos", "outside")), ("Martínez", ("~martinez", "outside")),
    ("Capital Federal", ("", "")), ("GBA Norte", ("", "")), ("", ("", "")),
])
def test_location_of(raw, expected):
    from watcher.valuation.features import location_of
    assert location_of(raw) == expected


def test_rare_categories_are_unknown_to_the_model():
    rows = synthetic.rows(n=200)
    rows[0].features["location"] = "Agronomía"            # one unit only
    enc = model.Encoder.fit(rows)
    assert "Agronomía" not in enc.codes["location"] and "Palermo" in enc.codes["location"]


def test_units_in_thin_locations_get_no_estimate():
    rows = synthetic.rows(n=400)
    lone = Row("x", rows[0].when, 0.0, {**rows[0].features, "location": "~olivos", "zone": "outside"}, 9999)
    assert model.supported(rows, [lone, rows[1]]) == [rows[1]]
    assert 9999 not in model.out_of_fold(rows, [lone])


def test_breakdown_ranks_the_worst_group_first():
    rows = synthetic.rows(n=40)
    results = [(r, (r.price * (2 if r.site == "Hakim" else 1.01),) * 3) for r in rows]
    worst = model.breakdown(results, model.DIAGNOSES["site"])
    assert worst[0][0] == "Hakim" and worst[0][2] == pytest.approx(1.0)


def test_homes_with_a_location_only_and_the_rest_is_counted(market):
    from collections import Counter

    from watcher.valuation.features import Exclusions

    site = Site.objects.get()
    for pid, kind, hood, m2 in (("g1", "Cochera", "Palermo", "40"), ("t1", "Terreno", "Palermo", "40"),
                                ("n1", "Departamento", "", "40"), ("w1", "Galpón", "Palermo", "40"),
                                ("x-semi", "Semipiso", "Palermo", None)):
        li = Listing.objects.create(site=site, publication_id=pid, canonical_url=f"https://s.example/{pid}",
                                    operation_type=Operation.SALE, property_type=kind, neighborhood=hood)
        Observation.objects.create(listing=li, native_price=Decimal("90000"), native_currency="USD",
                                   covered_m2=Decimal(m2) if m2 else None, surface_kind=SurfaceKind.COVERED)
    excluded = Exclusions()
    assert len(training_rows(excluded)) == 800
    assert excluded.reasons == Counter({"not a home (cochera)": 1, "not a home (terreno)": 1, "no location": 1,
                                        "not a home (otro)": 1, "no surface": 1, "implausible USD/m²": 1})
    assert excluded.other_types == Counter({"Galpón": 1})        # what to teach property_kind next
    [(site_name, [(_, _, price, m2, basis)])] = excluded.implausible_by_site()
    assert (site_name, price, m2, basis) == ("S", 1500.0, 50.0, "covered")


def test_value_listings_diagnose_prints_the_breakdown(market):
    from io import StringIO
    out = StringIO()
    call_command("value_listings", "--folds", "3", "--dry-run", "--diagnose", stdout=out)
    text = out.getvalue()
    for heading in ("by kind", "by zone", "by site", "by location", "by listed"):
        assert heading in text
    assert "left out:     1 implausible USD/m²" in text
    assert "implausible USD/m² (outside 300-15000) by site" in text and "= USD 30/m²" in text


@pytest.mark.parametrize("raw, kind", [("Departamentos", "departamento"), ("Casas", "casa"), ("PHs", "ph"),
                                       ("Terrenos", "terreno"), ("Oficinas", "oficina"), ("Locales comerciales", "local"),
                                       ("Cocheras", "cochera"), ("Depósito", "otro"), ("Quinta", "otro")])
def test_plural_types(raw, kind):
    assert property_kind(raw) == kind


@pytest.mark.parametrize("ptype, url, address, kind", [
    ("", "https://x.com.ar/propiedad/departamento-en-venta-en-belgrano-123", "Cuba 2200", "departamento"),
    ("", "https://x.com.ar/p/9-PH-en-Venta-en-Villa-Urquiza", "Monroe 5100", "ph"),
    ("", "https://x.com.ar/ficha/4411", "Casa Venta Santa Clara Sur 5 Ambientes", "casa"),
    ("", "https://x.com.ar/ficha/4411", "Cuba 2200", "otro"),
    ("Galpón", "https://x.com.ar/propiedad/departamento-1", "Cuba 2200", "otro"),   # a published type wins
])
def test_kind_from_the_link_when_the_site_publishes_none(ptype, url, address, kind):
    from types import SimpleNamespace

    from watcher.valuation.features import kind_of
    assert kind_of(SimpleNamespace(property_type=ptype, canonical_url=url, address_block=address)) == kind


def test_diagnose_lists_units_without_type_or_surface_by_site(market):
    from watcher.valuation.features import Exclusions

    site = Site.objects.get()
    for pid, kind, m2 in (("e1", "", "40"), ("e2", "Departamento", None)):
        li = Listing.objects.create(site=site, publication_id=pid, canonical_url=f"https://s.example/ficha/{pid}",
                                    operation_type=Operation.SALE, property_type=kind, neighborhood="Palermo")
        Observation.objects.create(listing=li, native_price=Decimal("90000"), native_currency="USD",
                                   covered_m2=Decimal(m2) if m2 else None, surface_kind=SurfaceKind.COVERED)
    excluded = Exclusions()
    from io import StringIO

    training_rows(excluded)
    assert excluded.by_site["no property type"] == {"S": 1}
    assert excluded.by_site["no surface"] == {"S": 1}
    out = StringIO()
    call_command("value_listings", "--folds", "3", "--dry-run", "--diagnose", stdout=out)
    assert "no property type, by site" in out.getvalue() and "no surface, by site" in out.getvalue()


# -- cycle keeps the estimates fresh (Issue #233) ---------------------------------------------------

def test_valuation_is_due_daily_and_can_be_left_to_the_owner(db, settings):
    from datetime import timedelta

    from django.utils import timezone

    from watcher.valuation.service import valuation_due

    settings.WATCHER = {**settings.WATCHER, "VALUATION_EVERY_DAYS": 1}
    assert valuation_due()
    run = ValuationRun.objects.create(rows=0)
    assert not valuation_due()
    ValuationRun.objects.filter(pk=run.pk).update(created_at=timezone.now() - timedelta(hours=23, minutes=30))
    assert valuation_due()                         # the next day's cycle at the same hour runs it
    settings.WATCHER = {**settings.WATCHER, "VALUATION_EVERY_DAYS": 0}
    assert not valuation_due()


def test_cycle_retrains_before_the_push_when_due(db, settings, monkeypatch):
    from io import StringIO

    settings.WATCHER = {**settings.WATCHER, "VALUATION_EVERY_DAYS": 1, "REQUEST_DELAY_SECONDS": 0}
    calls = []

    def fake_run_valuation(**kw):
        calls.append(kw)
        run = ValuationRun.objects.create(rows=3800, passed=False, flags_shown=True,
                                          metrics={"mape": 0.231, "coverage": 0.79})
        return run, {1: (1, 1, 1), 2: (1, 1, 1)}

    monkeypatch.setattr("watcher.valuation.service.run_valuation", fake_run_valuation)
    monkeypatch.setattr("watcher.management.commands.cycle.call_command", lambda *a, **k: None)
    out = StringIO()
    call_command("cycle", "--no-cloud", stdout=out)
    assert "== valuation" in out.getvalue()
    assert "3800 units, MAPE 23.1%: flags only; 2 listings estimated" in out.getvalue()
    call_command("cycle", "--no-cloud", stdout=StringIO())
    assert len(calls) == 1                          # ran today: not again
    call_command("cycle", "--no-cloud", "--no-crawl", stdout=StringIO())
    assert len(calls) == 1


def test_status_reports_the_valuation_state(db):
    from io import StringIO

    out = StringIO()
    call_command("status", stdout=out)
    assert "Valuation: never run" in out.getvalue()
    ValuationRun.objects.create(rows=3800, passed=False, flags_shown=True, metrics={"mape": 0.232, "coverage": 0.794})
    out = StringIO()
    call_command("status", stdout=out)
    assert "3800 units, MAPE 23.2%, coverage 79.4%; viewer shows 'below expected' flags only" in out.getvalue()
