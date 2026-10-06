"""Issue #108: objective quality gates, probation and activation replace the human enable step."""
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command

from watcher.models import (
    Currency,
    Listing,
    ListingStatus,
    Observation,
    Operation,
    Platform,
    SearchCriteria,
    Site,
    SiteConfig,
    SiteHealth,
)
from watcher.notify.base import Notifier
from watcher.platforms.base import ParsedListing
from watcher.platforms.site_specs import spec_for_host
from watcher.services import site_quality
from watcher.services.alerts import run_alerts
from watcher.services.ingest import ingest_site

from .conftest import FakeClient, fixture

BASE = "https://agency.example"


def _pl(i=1, **kw):
    fields = dict(
        publication_id=str(i), canonical_url=f"{BASE}/p/{i}", operation_type=Operation.SALE,
        property_type="Departamento", neighborhood="Villa Urquiza", address_block="Giribone 2300",
        native_price=Decimal("90000"), native_currency=Currency.USD,
        covered_m2=None, total_m2=Decimal("50"), rooms=2,
    )
    fields.update(kw)
    return ParsedListing(**fields)


def _good(n=5):
    return [_pl(i) for i in range(n)]


# --- the gates ----------------------------------------------------------------------------------

def test_a_clean_catalog_passes():
    rep = site_quality.assess(_good(), BASE)
    assert rep.ok and rep.metrics["listings"] == 5


def test_too_few_listings_cannot_be_judged():
    rep = site_quality.assess(_good(2), BASE)
    assert not rep.ok and "too few listings" in rep.failures[0]
    assert site_quality.assess(_good(2), BASE, min_listings=1).ok  # dedicated adapters need only one


def test_duplicate_publication_ids_fail():
    listings = [_pl(1), _pl(1), _pl(2), _pl(3)]
    assert any("not unique" in f for f in site_quality.assess(listings, BASE).failures)


def test_links_that_leave_the_site_fail():
    listings = [_pl(i, canonical_url=f"https://ads.example/{i}") for i in range(4)]
    assert any("point at agency.example" in f for f in site_quality.assess(listings, BASE).failures)
    assert site_quality.assess(listings, "https://www.ads.example").ok   # www and apex count as the same host


def test_consultar_placeholder_prices_are_not_a_price_and_not_an_error():
    listings = _good(9) + [_pl(99, native_price=Decimal("1"))]            # "USD 1" means consultar
    rep = site_quality.assess(listings, BASE)
    assert rep.ok and rep.metrics["plausible_prices"] == 0.9


def test_pesos_read_as_dollars_or_vice_versa_fail():
    # US$ 695.000 read as 695 pesos (the Desimone Grillo bug)
    misread = [_pl(i, native_price=Decimal("695"), native_currency=Currency.ARS) for i in range(5)]
    assert any("implausible" in f for f in site_quality.assess(misread, BASE).failures)
    # a price with no currency cannot be trusted either
    assert site_quality.price_state(_pl(native_currency="")) == "implausible"
    # but a normal peso price is fine
    assert site_quality.price_state(_pl(native_price=Decimal("90000000"), native_currency=Currency.ARS)) == "plausible"


def test_mostly_unpriced_catalog_fails():
    listings = [_pl(i, native_price=None) for i in range(5)]
    assert any("believable price" in f for f in site_quality.assess(listings, BASE).failures)


def test_no_location_fails():
    listings = [_pl(i, neighborhood="", address_block="") for i in range(5)]
    assert any("neighborhood or address" in f for f in site_quality.assess(listings, BASE).failures)


# --- probation: ingest re-checks, then counts down -------------------------------------------------

@pytest.fixture
def probation_site(db):
    site = Site.objects.create(name="Guimat", base_url="https://guimatpropiedades.com.ar", platform=Platform.OTHER)
    SiteConfig.objects.create(site=site, spec=spec_for_host("guimatpropiedades.com.ar"),
                              selector_origin=SiteConfig.Origin.MANUAL)
    SiteHealth.objects.create(site=site, probation_runs_left=2)
    return site


def _guimat_client(html):
    return FakeClient({"https://guimatpropiedades.com.ar/venta?flo%5B%5D=24753": html})


def test_probation_run_that_passes_counts_down_and_writes(probation_site):
    report = ingest_site(probation_site, fx=None, client=_guimat_client(fixture("guimat_venta.html")))
    assert not report.anomaly and Listing.objects.filter(site=probation_site).exists()
    probation_site.health.refresh_from_db()
    assert probation_site.health.probation_runs_left == 1
    ingest_site(probation_site, fx=None, client=_guimat_client(fixture("guimat_venta.html")))
    probation_site.health.refresh_from_db()
    assert probation_site.health.probation_runs_left == 0 and not probation_site.health.paused


def test_probation_run_that_fails_the_gates_pauses_and_writes_nothing(probation_site):
    broken = fixture("guimat_venta.html").replace("U$S", "$")        # currency read as pesos: implausible
    report = ingest_site(probation_site, fx=None, client=_guimat_client(broken))
    assert report.anomaly
    probation_site.health.refresh_from_db()
    assert probation_site.health.paused and "probation check failed" in probation_site.health.note
    assert probation_site.health.probation_runs_left == 2             # not consumed by a failed run
    assert not Listing.objects.filter(site=probation_site).exists()   # nothing it read was stored


def test_a_site_not_on_probation_is_not_reassessed(probation_site):
    SiteHealth.objects.filter(site=probation_site).update(probation_runs_left=0)
    broken = fixture("guimat_venta.html").replace("U$S", "$")
    report = ingest_site(probation_site, fx=None, client=_guimat_client(broken))
    assert not report.anomaly   # established sites keep the old behavior (parse anomalies only)


# --- alerts wait for probation to end ----------------------------------------------------------------

class _Recording(Notifier):
    def __init__(self):
        self.sends = []

    def send(self, subject, items):
        self.sends.append(list(items))


def test_alerts_for_a_probation_site_are_held_then_released(db):
    SearchCriteria.objects.create(
        name="v1", enabled=True, neighborhoods=["Villa Urquiza"], operation_type=Operation.SALE,
        price_currency=Currency.USD, price_min=45000, price_max=80000, m2_min=35)
    site = Site.objects.create(name="New", base_url="https://n.example", platform="other")
    health = SiteHealth.objects.create(site=site, probation_runs_left=1)
    listing = Listing.objects.create(
        site=site, publication_id="1", canonical_url="https://n.example/1", operation_type=Operation.SALE,
        property_type="Departamento", neighborhood="Villa Urquiza", address_block="Giribone 2300",
        status=ListingStatus.ACTIVE)
    Observation.objects.create(listing=listing, native_price=Decimal("60000"), native_currency=Currency.USD,
                               total_m2=Decimal("50"), surface_kind="total", rooms=2)
    held = _Recording()
    assert run_alerts([], notifier=held) == 0 and held.sends == []     # probation: quiet
    health.probation_runs_left = 0
    health.save()
    released = _Recording()
    assert run_alerts([], notifier=released) == 1                      # probation over: the match alerts once
    assert [i.title for i in released.sends[0]] == ["1 new match"]


# --- activate_sites ---------------------------------------------------------------------------------

class _Resp:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status


class _Fetcher:
    def __init__(self, routes):
        self.routes = routes
        self.user_agent = "PropertyWatcher/test"

    def get(self, url, headers=None, check_robots=True, redirect_guard=None):
        body = self.routes.get(url)
        return _Resp("", 404) if body is None else _Resp(body)

    def close(self):
        pass


def _activate(monkeypatch, routes, **opts):
    monkeypatch.setattr("watcher.management.commands.activate_sites.build_fetcher", lambda: _Fetcher(routes))
    out = StringIO()
    call_command("activate_sites", stdout=out, **opts)
    return out.getvalue()


def _pending(host="guimatpropiedades.com.ar", *, with_config=True, platform=Platform.OTHER):
    site = Site.objects.create(name="Guimat", base_url=f"https://{host}", platform=platform, enabled=False)
    if with_config:
        SiteConfig.objects.create(site=site, spec=spec_for_host(host), selector_origin=SiteConfig.Origin.MANUAL)
    SiteHealth.objects.create(site=site)
    return site


GUIMAT = {"https://guimatpropiedades.com.ar/robots.txt": "",
          "https://guimatpropiedades.com.ar/venta?flo%5B%5D=24753": None}


@pytest.mark.django_db
def test_activate_sites_enables_a_passing_site_on_probation(monkeypatch):
    site = _pending()
    monkeypatch.setattr("watcher.services.site_quality.MIN_LISTINGS", 2)   # the saved fixture has two cards
    routes = dict(GUIMAT, **{"https://guimatpropiedades.com.ar/venta?flo%5B%5D=24753": fixture("guimat_venta.html")})
    out = _activate(monkeypatch, routes)
    site.refresh_from_db()
    assert site.enabled and site.health.probation_runs_left == 3
    assert "enabled" in out and "1 site(s) enabled" in out


@pytest.mark.django_db
def test_activate_sites_persists_a_seed_spec_for_a_legacy_site(monkeypatch):
    site = _pending(with_config=False, platform=Platform.TOKKO)
    monkeypatch.setattr("watcher.services.site_quality.MIN_LISTINGS", 2)
    routes = dict(GUIMAT, **{"https://guimatpropiedades.com.ar/venta?flo%5B%5D=24753": fixture("guimat_venta.html")})

    _activate(monkeypatch, routes)

    site.refresh_from_db()
    config = SiteConfig.objects.get(site=site)
    assert site.enabled and site.platform == Platform.OTHER
    assert config.selector_origin == SiteConfig.Origin.MANUAL
    assert config.spec == spec_for_host("guimatpropiedades.com.ar")


@pytest.mark.django_db
def test_activate_sites_dry_run_does_not_persist_a_resolved_seed(monkeypatch):
    site = _pending(with_config=False, platform=Platform.TOKKO)
    monkeypatch.setattr("watcher.services.site_quality.MIN_LISTINGS", 2)
    routes = dict(GUIMAT, **{"https://guimatpropiedades.com.ar/venta?flo%5B%5D=24753": fixture("guimat_venta.html")})

    _activate(monkeypatch, routes, dry_run=True)

    site.refresh_from_db()
    assert not site.enabled and site.platform == Platform.TOKKO
    assert not SiteConfig.objects.filter(site=site).exists()


@pytest.mark.django_db
def test_activate_sites_leaves_a_failing_site_disabled_with_the_reason(monkeypatch):
    site = _pending()
    out = _activate(monkeypatch, GUIMAT)                  # the catalog page is a 404
    site.refresh_from_db()
    assert not site.enabled
    assert "stays disabled" in out and "0 site(s) enabled" in out


@pytest.mark.django_db
def test_activate_sites_dry_run_changes_nothing(monkeypatch):
    site = _pending()
    monkeypatch.setattr("watcher.services.site_quality.MIN_LISTINGS", 2)
    routes = dict(GUIMAT, **{"https://guimatpropiedades.com.ar/venta?flo%5B%5D=24753": fixture("guimat_venta.html")})
    out = _activate(monkeypatch, routes, dry_run=True)
    site.refresh_from_db()
    assert not site.enabled and "dry run" in out


@pytest.mark.django_db
def test_activate_sites_ignores_sites_that_already_ran(monkeypatch):
    site = _pending()
    SiteHealth.objects.filter(site=site).update(last_run_at="2026-09-01T00:00:00Z")   # disabled on purpose
    out = _activate(monkeypatch, GUIMAT)
    assert "No disabled sites waiting" in out
