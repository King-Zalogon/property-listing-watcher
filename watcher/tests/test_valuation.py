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
    assert m.n == 960 and len(m.folds) == 4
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
                                       ("PH", "ph"), ("Casa", "casa"), ("Cochera", "cochera"),
                                       ("Lote", "terreno"), ("Galpón", "otro")])
def test_property_kind(raw, kind):
    assert property_kind(raw) == kind


# -- the database side ---------------------------------------------------------------------------

@pytest.fixture
def market(db):
    """The synthetic market stored as listings, with one implausible price and one rent."""
    site = Site.objects.create(name="S", base_url="https://s.example", platform="tokko")
    now = timezone.now()
    listings, observations = [], []
    for r in synthetic.rows(n=800):
        m2 = Decimal(str(round(math.exp(r.features["log_m2"]), 1)))
        listings.append(Listing(site=site, publication_id=r.key, canonical_url=f"https://s.example/{r.key}",
                                operation_type=Operation.SALE, property_type=r.features["property_type"],
                                neighborhood=r.features["barrio"], first_seen=now - timedelta(days=400) + (r.when - synthetic.EPOCH)))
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
    assert f["barrio"] in synthetic.BARRIO_USD_M2 and f["property_type"] in synthetic.TYPES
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
