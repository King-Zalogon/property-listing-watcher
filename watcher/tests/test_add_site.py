"""Prompt #10 Part D: add_site --auto-approve gates.

Unit tests exercise Command._gate_failures / _listing_has_real_minimal_fields
directly for precise, exhaustive per-gate coverage. Integration tests run the
full command (offline, via a fake fetcher) for the pass path and one
representative failure path, confirming actual DB behavior end to end.
"""
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from watcher.management.commands.add_site import Command
from watcher.models import Currency, Operation, Platform, Site, SiteConfig
from watcher.platforms.base import CrawlResult, ParsedListing
from watcher.platforms.generic import GenericConfigAdapter
from watcher.platforms.site_specs import spec_for_host
from watcher.services.ingest import build_adapter

from .conftest import fixture

BASE_URL = "https://elitepropiedades.com.ar"


def _pl(**overrides):
    fields = dict(
        publication_id="1", canonical_url=f"{BASE_URL}/p/1",
        operation_type=Operation.SALE, property_type="Departamento",
        neighborhood="Villa Urquiza", address_block="Giribone 2300",
        native_price=Decimal("60000"), native_currency=Currency.USD,
        covered_m2=None, total_m2=Decimal("47"), rooms=2,
    )
    fields.update(overrides)
    return ParsedListing(**fields)


def _result(**overrides):
    fields = dict(listings=[_pl()], complete=True, pages_fetched=1, note="", anomaly=False)
    fields.update(overrides)
    return CrawlResult(**fields)


# --- unit: gate logic --------------------------------------------------------

def test_all_gates_pass_for_a_clean_result():
    assert Command()._gate_failures(Platform.TOKKO, _result()) == []


def test_gate1_is_quality_not_platform_an_unknown_platform_can_pass():
    # Issue #108: "platform is other" no longer sends a site to a human; three clean listings do.
    listings = [_pl(publication_id=str(i), canonical_url=f"{BASE_URL}/p/{i}") for i in range(3)]
    assert Command()._gate_failures(Platform.OTHER, _result(listings=listings), BASE_URL) == []


def test_gate1_unknown_platform_needs_three_listings_to_be_judged():
    failures = Command()._gate_failures(Platform.OTHER, _result(), BASE_URL)   # a single listing
    assert len(failures) == 1 and "gate 1 (quality)" in failures[0] and "too few" in failures[0]


def test_gate1_quality_catches_a_misread_currency():
    listings = [_pl(publication_id=str(i), canonical_url=f"{BASE_URL}/p/{i}",
                    native_price=Decimal("695"), native_currency=Currency.ARS) for i in range(3)]
    failures = Command()._gate_failures(Platform.TOKKO, _result(listings=listings), BASE_URL)
    assert any("gate 1 (quality)" in f and "price" in f for f in failures)


def test_gate2_fails_for_incomplete_enumeration():
    failures = Command()._gate_failures(Platform.TOKKO, _result(complete=False))
    assert len(failures) == 1
    assert "gate 2" in failures[0]


def test_gate3_fails_for_zero_listings():
    failures = Command()._gate_failures(Platform.TOKKO, _result(listings=[]))
    assert len(failures) == 1
    assert "gate 3" in failures[0]


def test_gate4_fails_when_no_listing_has_real_minimal_fields():
    bad = _pl(native_price=None, property_type="", neighborhood="", address_block="")  # only 0-2 populated
    failures = Command()._gate_failures(Platform.TOKKO, _result(listings=[bad]))
    assert len(failures) == 1
    assert "gate 4" in failures[0]


def test_gate4_passes_with_null_price_but_3_other_populated_fields():
    # Consultar/null price is acceptable if the parser is clearly working.
    pl = _pl(native_price=None, property_type="Departamento", neighborhood="Villa Urquiza",
              address_block="Giribone 2300")
    assert Command()._listing_has_real_minimal_fields(pl) is True


def test_gate4_fails_without_publication_id_or_canonical_url():
    assert Command()._listing_has_real_minimal_fields(_pl(publication_id="")) is False
    assert Command()._listing_has_real_minimal_fields(_pl(canonical_url="")) is False


def test_multiple_gate_failures_all_reported():
    failures = Command()._gate_failures(Platform.OTHER, _result(complete=False, listings=[]))
    assert len(failures) == 2  # complete, count -- gates 1 and 4 are moot on 0 listings


# --- integration: full command, offline -------------------------------------

class FakeResponse:
    def __init__(self, text="", status_code=200):
        self.text = text
        self.status_code = status_code


class FakeFetcher:
    def __init__(self, routes):
        self.routes = routes
        self.user_agent = "PropertyWatcher/test"

    def get(self, url, headers=None, check_robots=True, redirect_guard=None):
        body, status = self.routes.get(url, ("", 404))
        return FakeResponse(body, status)

    def close(self):
        pass


@pytest.mark.django_db
def test_auto_approve_pass_saves_and_enables(monkeypatch):
    routes = {
        BASE_URL + "/robots.txt": ("", 404),
        BASE_URL: (fixture("elite_venta.html"), 200),
        BASE_URL + "/venta/": (fixture("elite_venta.html"), 200),
    }
    monkeypatch.setattr(
        "watcher.management.commands.add_site.build_fetcher", lambda: FakeFetcher(routes)
    )
    out = StringIO()
    call_command("add_site", BASE_URL, "--auto-approve", stdout=out)
    text = out.getvalue()
    assert "Auto-approved and enabled" in text

    site = Site.objects.get(base_url=BASE_URL)
    assert site.enabled is True
    assert SiteConfig.objects.filter(site=site).exists()


@pytest.mark.django_db
def test_manual_host_spec_wins_and_survives_in_the_saved_site_config(monkeypatch):
    base = "https://guimatpropiedades.com.ar"
    routes = {
        base + "/robots.txt": ("", 404),
        base: ('<html><img src="https://static.tokkobroker.com/x.jpg"></html>', 200),
        base + "/venta?flo%5B%5D=24753": (fixture("guimat_venta.html"), 200),
    }
    monkeypatch.setattr(
        "watcher.management.commands.add_site.build_fetcher", lambda: FakeFetcher(routes)
    )
    monkeypatch.setattr("watcher.services.site_quality.MIN_LISTINGS", 2)

    call_command("add_site", base, "--auto-approve", stdout=StringIO())

    site = Site.objects.get(base_url=base)
    config = SiteConfig.objects.get(site=site)
    assert site.platform == Platform.OTHER
    assert config.selector_origin == SiteConfig.Origin.MANUAL
    assert config.spec == spec_for_host("guimatpropiedades.com.ar")
    assert isinstance(build_adapter(site, client=None), GenericConfigAdapter)


@pytest.mark.django_db
def test_unknown_platform_writes_nothing_even_with_auto_approve(monkeypatch):
    # Homepage has no known-platform markers at all -> no adapter resolvable,
    # so the command reports "unsupported" and returns before the gate check
    # even runs -- unknown platforms were already rejected before Part D;
    # --auto-approve doesn't change that (gate 1 codifies the same rule for
    # the case a spec DOES resolve but the platform is still unclassified).
    routes = {
        BASE_URL + "/robots.txt": ("", 404),
        BASE_URL: ("<html><body>Nothing recognizable here.</body></html>", 200),
    }
    monkeypatch.setattr(
        "watcher.management.commands.add_site.build_fetcher", lambda: FakeFetcher(routes)
    )
    out = StringIO()
    call_command("add_site", BASE_URL, "--auto-approve", stdout=out)
    text = out.getvalue()
    assert "No preset for platform 'other'" in text
    assert not Site.objects.filter(base_url=BASE_URL).exists()


@pytest.mark.django_db
def test_auto_approve_gate3_fail_writes_nothing(monkeypatch):
    # Known platform (Tokko), clean complete enumeration, but zero listings
    # parsed -- gate 3 fails.
    tokko_base = "https://hakim.example.com"
    empty = fixture("venta_end.html")  # 20 bytes: just the sentinel fragment
    routes = {
        tokko_base + "/robots.txt": ("", 404),
        tokko_base: (fixture("venta_page1.html"), 200),  # for platform detection only
        tokko_base + "/Venta": (empty, 200),
        tokko_base + "/Venta?p=2": (empty, 200),
    }
    monkeypatch.setattr(
        "watcher.management.commands.add_site.build_fetcher", lambda: FakeFetcher(routes)
    )
    out = StringIO()
    call_command("add_site", tokko_base, "--auto-approve", stdout=out)
    text = out.getvalue()
    assert "Auto-approve gates failed" in text
    assert "gate 3" in text
    assert not Site.objects.filter(base_url=tokko_base).exists()


@pytest.mark.django_db
def test_save_flow_unaffected_stays_disabled(monkeypatch):
    routes = {
        BASE_URL + "/robots.txt": ("", 404),
        BASE_URL: (fixture("elite_venta.html"), 200),
        BASE_URL + "/venta/": (fixture("elite_venta.html"), 200),
    }
    monkeypatch.setattr(
        "watcher.management.commands.add_site.build_fetcher", lambda: FakeFetcher(routes)
    )
    call_command("add_site", BASE_URL, "--save", stdout=StringIO())
    site = Site.objects.get(base_url=BASE_URL)
    assert site.enabled is False


def test_save_and_auto_approve_together_is_an_error(db):
    with pytest.raises(CommandError):
        call_command("add_site", BASE_URL, "--save", "--auto-approve", stdout=StringIO())
