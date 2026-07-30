"""Prompt #20: first-seen date/age display + "seen" review flag on matches.

Covers: days-ago label (0/1/plural), the matches-page column + checkbox, the
login-required toggle endpoint, the dimmed-row styling, and the auto-clear of
`seen` when a genuine price change is detected during ingest (but not on an
unchanged re-scrape).
"""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from watcher.models import (
    Currency,
    Listing,
    Observation,
    Operation,
    Platform,
    SearchCriteria,
    Site,
)
from watcher.services.matching import days_ago_label


# --- days-ago label ---------------------------------------------------------

@pytest.mark.parametrize("delta_days,expected", [
    (0, "today"),
    (1, "1 day ago"),
    (5, "5 days ago"),
    (30, "30 days ago"),
])
def test_days_ago_label(delta_days, expected):
    now = timezone.now()
    assert days_ago_label(now - timedelta(days=delta_days), now=now) == expected


def test_days_ago_label_future_reads_as_today():
    # Clock skew (first_seen slightly ahead) must not print a negative count.
    now = timezone.now()
    assert days_ago_label(now + timedelta(hours=2), now=now) == "today"


# --- fixtures ---------------------------------------------------------------

@pytest.fixture
def match_world(db):
    SearchCriteria.objects.create(
        name="vu", enabled=True, neighborhoods=["Villa Urquiza"],
        operation_type=Operation.SALE, price_currency=Currency.USD,
        price_min=Decimal("45000"), price_max=Decimal("80000"), m2_min=Decimal("35"),
    )
    site = Site.objects.create(name="Hakim", base_url="https://x", platform=Platform.TOKKO)
    listing = Listing.objects.create(
        site=site, publication_id="9", canonical_url="https://x/p/9-depto",
        operation_type=Operation.SALE, property_type="Departamento",
        neighborhood="Villa Urquiza", address_block="Calle Falsa 123",
        first_seen=timezone.now() - timedelta(days=5),
    )
    Observation.objects.create(
        listing=listing, native_price=Decimal("60000"),
        native_currency=Currency.USD, total_m2=Decimal("47"), surface_kind="total",
    )
    return listing


# --- model default ----------------------------------------------------------

def test_seen_defaults_false(match_world):
    assert match_world.seen is False


# --- matches page rendering --------------------------------------------------

def test_matches_page_shows_first_seen_and_age(admin_client, match_world):
    resp = admin_client.get("/")
    assert resp.status_code == 200
    body = resp.content.decode()
    assert "First seen" in body                       # column header
    # The template renders first_seen with the |date filter, i.e. in the
    # project's local time zone -- compare against localtime, not raw UTC, or
    # this flakes across the UTC/local date boundary late in the local evening.
    date_str = timezone.localtime(timezone.now() - timedelta(days=5)).strftime("%Y-%m-%d")
    assert date_str in body                            # the date itself
    assert "5 days ago" in body                        # the age


def test_matches_page_shows_seen_checkbox_unchecked(admin_client, match_world):
    body = admin_client.get("/").content.decode()
    assert 'name="seen"' in body
    assert "checked" not in body                       # default unchecked
    assert 'class="seen-row"' not in body              # row not dimmed (class only in CSS)


def test_matches_page_dims_seen_row_and_checks_box(admin_client, match_world):
    match_world.seen = True
    match_world.save(update_fields=["seen"])
    body = admin_client.get("/").content.decode()
    assert 'class="seen-row"' in body                  # visual de-emphasis applied to the row
    assert "checked" in body                           # box reflects state


# --- toggle endpoint --------------------------------------------------------

def test_toggle_seen_persists(admin_client, match_world):
    resp = admin_client.post("/matches/seen/",
                             {"listing_id": match_world.pk, "seen": "on"})
    assert resp.status_code == 302
    match_world.refresh_from_db()
    assert match_world.seen is True

    # Posting without the checkbox value clears it (checkbox unticked).
    admin_client.post("/matches/seen/", {"listing_id": match_world.pk})
    match_world.refresh_from_db()
    assert match_world.seen is False


def test_toggle_seen_requires_login(client, match_world):
    resp = client.post("/matches/seen/", {"listing_id": match_world.pk, "seen": "on"})
    assert resp.status_code == 302
    assert "/admin/login/" in resp["Location"]
    match_world.refresh_from_db()
    assert match_world.seen is False                   # anonymous write blocked


# --- ingest: price change clears seen ---------------------------------------

def _price_pl(price):
    """A minimal parsed-listing stand-in matching the ingest fixture shape."""
    from types import SimpleNamespace
    return SimpleNamespace(
        publication_id="9", canonical_url="https://x/p/9-depto",
        operation_type=Operation.SALE, property_type="Departamento",
        neighborhood="Villa Urquiza", address_block="Calle Falsa 123",
        source_agency="", availability="available",
        native_price=Decimal(price), native_currency=Currency.USD,
        covered_m2=None, total_m2=Decimal("47"), surface_kind="total", rooms=2,
        has_core_fields=lambda: True,
    )


class _Result:
    def __init__(self, listings):
        self.listings = listings
        self.pages_fetched = 1
        self.complete = True
        self.anomaly = False
        self.note = ""


def _ingest_with(monkeypatch, site, listings):
    """Run ingest_site with the adapter stubbed to yield `listings`."""
    from watcher.services import ingest as ingest_mod

    class FakeAdapter:
        def __init__(self, *a, **k):
            pass
        def crawl(self):
            return _Result(listings)

    monkeypatch.setattr(ingest_mod, "build_adapter", lambda site, client: FakeAdapter())
    return ingest_mod.ingest_site(site, client=object())


def test_price_change_clears_seen(match_world, monkeypatch):
    # Mark seen, then re-scrape at a different price -> a detected price change
    # must revert seen to False (a re-priced listing deserves a fresh look).
    match_world.seen = True
    match_world.save(update_fields=["seen"])

    report = _ingest_with(monkeypatch, match_world.site, [_price_pl("70000")])

    assert len(report.price_changes) == 1
    match_world.refresh_from_db()
    assert match_world.seen is False


def test_no_price_change_keeps_seen(match_world, monkeypatch):
    # Re-scrape at the SAME price -> no price change -> seen must survive.
    match_world.seen = True
    match_world.save(update_fields=["seen"])

    report = _ingest_with(monkeypatch, match_world.site, [_price_pl("60000")])

    assert report.price_changes == []
    match_world.refresh_from_db()
    assert match_world.seen is True
