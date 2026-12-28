"""The local-only matches page."""
from decimal import Decimal

import pytest

from watcher.models import (
    Currency,
    Listing,
    Observation,
    Operation,
    Platform,
    SearchCriteria,
    Site,
    SiteHealth,
)


@pytest.fixture
def site(db):
    return Site.objects.create(name="Hakim", base_url="https://x", platform=Platform.TOKKO)


def test_matches_page_requires_login(client, db):
    resp = client.get("/")
    assert resp.status_code == 302
    assert resp.url.startswith("/admin/login/")


def test_matches_page_renders_empty(admin_client, db):
    resp = admin_client.get("/")
    assert resp.status_code == 200
    assert b"No matching listings" in resp.content


def test_matches_page_lists_a_match(admin_client, site):
    SearchCriteria.objects.create(
        name="vu", neighborhoods=["Villa Urquiza"], operation_type=Operation.SALE,
        price_currency=Currency.USD, price_min=Decimal("45000"),
        price_max=Decimal("80000"), m2_min=Decimal("35"),
    )
    listing = Listing.objects.create(
        site=site, publication_id="9", canonical_url="https://x/p/9-depto",
        operation_type=Operation.SALE, property_type="Departamento",
        neighborhood="Villa Urquiza", address_block="Calle Falsa 123",
    )
    Observation.objects.create(
        listing=listing, native_price=Decimal("60000"),
        native_currency=Currency.USD, total_m2=Decimal("47"),
    )
    resp = admin_client.get("/")
    assert resp.status_code == 200
    assert b"<table class=\"stack\">" in resp.content
    assert b"Calle Falsa 123" in resp.content
    assert b"https://x/p/9-depto" in resp.content  # working source link


def test_matches_page_shows_cost_per_m2_column(admin_client, site):
    SearchCriteria.objects.create(
        name="vu", neighborhoods=["Villa Urquiza"], operation_type=Operation.SALE,
        price_currency=Currency.USD, price_min=Decimal("45000"),
        price_max=Decimal("80000"), m2_min=Decimal("35"),
    )
    listing = Listing.objects.create(
        site=site, publication_id="9", canonical_url="https://x/p/9-depto",
        operation_type=Operation.SALE, property_type="Departamento",
        neighborhood="Villa Urquiza", address_block="Calle Falsa 123",
    )
    Observation.objects.create(
        listing=listing, native_price=Decimal("65000"),
        native_currency=Currency.USD, total_m2=Decimal("48.87"), surface_kind="total",
    )
    resp = admin_client.get("/")
    assert b"Cost/m\xc2\xb2" in resp.content  # column header
    assert "USD 1.330/m²" in resp.content.decode()  # 65000 / 48.87 ~= 1330 (es-ar grouping)
    assert b'<span class="kind">total</span>' in resp.content


def test_paused_site_shows_banner(admin_client, site):
    SiteHealth.objects.create(site=site, paused=True, parse_anomaly=True, note="layout changed")
    resp = admin_client.get("/")
    assert b"paused (parse anomaly)" in resp.content
    assert b"layout changed" in resp.content


def test_shutdown_confirm_and_post(client, db, monkeypatch):
    # Never let the real os._exit fire: it would kill the whole pytest run
    # once any later test outlasts its 1s delay.
    monkeypatch.setattr("watcher.views._stop_server_soon", lambda: None)
    # GET shows the confirmation page (no server kill).
    resp = client.get("/shutdown/")
    assert resp.status_code == 200
    assert b"Shut down Property Watcher" in resp.content
    # POST renders the "stopping" page (the os._exit thread is stubbed above).
    resp = client.post("/shutdown/")
    assert resp.status_code == 200
    assert b"safe to close" in resp.content


@pytest.mark.parametrize("url, is_open", [("/", False), ("/criteria/", False), ("/sites/", True), ("/runs/", True)])
def test_the_operations_pages_are_one_group_that_opens_on_its_own_pages(admin_client, match_world, url, is_open):
    """Issue #426: ten menu entries became four, plus the operations group."""
    html = admin_client.get(url).content.decode()
    group = html[html.index('<details class="nav-group"'):]
    assert group.split(">", 1)[0].endswith("open") is is_open
    group = group[:group.index("</details>")]
    for name in ("Duplicates", "Sites", "Runs", "Candidates", "Settings", "Admin"):
        assert f'nav-label">{name}<' in group
    for name in ("Matches", "All listings", "Criteria", "Shut down"):
        assert f'nav-label">{name}<' not in group
