"""In-app control panel: criteria edit, duplicate review, site toggle, settings."""
from decimal import Decimal

import pytest
from django.conf import settings as dj_settings
from django.core.management import call_command

from watcher.models import (
    Currency,
    DuplicateFlag,
    Listing,
    Observation,
    Operation,
    Platform,
    SearchCriteria,
    Site,
)


@pytest.fixture
def criteria(db):
    return SearchCriteria.objects.create(
        name="v1", enabled=True, neighborhoods=["Villa Urquiza"],
        operation_type=Operation.SALE, price_currency=Currency.USD,
        price_min=Decimal("45000"), price_max=Decimal("80000"), m2_min=Decimal("35"),
    )


def _form_data(**over):
    data = {
        "enabled": "on", "neighborhoods": "Villa Urquiza", "operation_type": "sale",
        "price_currency": "USD", "price_min": "45000", "price_max": "80000",
        "m2_min": "35", "property_types": "", "rooms_min": "", "rooms_max": "",
    }
    data.update(over)
    return data


# --- auth ---

def test_control_pages_require_login(client, criteria):
    # Prompt #10 Part C: the matches page now requires login too (previously
    # public) -- included alongside the other control-panel pages.
    for url in ("/", "/criteria/", "/duplicates/", "/sites/", "/settings/"):
        resp = client.get(url)
        assert resp.status_code == 302 and "/admin/login/" in resp["Location"], url


# --- criteria (D2) ---

def test_criteria_get_shows_values(admin_client, criteria):
    resp = admin_client.get("/criteria/")
    assert resp.status_code == 200
    assert b"Villa Urquiza" in resp.content


def test_criteria_save_reports_change(admin_client, criteria):
    resp = admin_client.post("/criteria/", _form_data(price_max="90000"), follow=True)
    assert resp.status_code == 200
    criteria.refresh_from_db()
    assert criteria.price_max == Decimal("90000")
    assert b"80000" in resp.content and b"90000" in resp.content  # before -> after


def test_criteria_validation_blocks_min_gt_max(admin_client, criteria):
    resp = admin_client.post("/criteria/", _form_data(price_min="90000", price_max="50000"))
    criteria.refresh_from_db()
    assert criteria.price_max == Decimal("80000")  # unchanged
    assert b"must be" in resp.content


# --- duplicates (D3) ---

@pytest.fixture
def pending_flag(db):
    sites = [Site.objects.create(name=n, base_url=f"https://{n}", platform=p)
             for n, p in (("Hakim", Platform.TOKKO), ("Mandia", Platform.PIXEL))]

    def mk(site, pid):
        l = Listing.objects.create(
            site=site, publication_id=pid, canonical_url=f"{site.base_url}/{pid}",
            operation_type=Operation.SALE, property_type="Departamento",
            neighborhood="Villa Urquiza", address_block="Giribone 2300",
            address_block_key="giribone 2300",
        )
        Observation.objects.create(listing=l, native_price=Decimal("80000"),
                                   native_currency=Currency.USD, total_m2=Decimal("47"),
                                   surface_kind="total", rooms=2)
        return l

    return DuplicateFlag.objects.create(
        listing_a=mk(sites[0], "1"), listing_b=mk(sites[1], "2"),
        match_reason="same block", status=DuplicateFlag.Status.PENDING,
    )


def test_duplicates_lists_pending(admin_client, pending_flag):
    resp = admin_client.get("/duplicates/")
    assert resp.status_code == 200
    assert b"Giribone 2300" in resp.content


def test_duplicates_confirm_removes_from_list(admin_client, pending_flag):
    resp = admin_client.post("/duplicates/",
                             {"flag_id": pending_flag.pk, "decision": "confirm"}, follow=True)
    pending_flag.refresh_from_db()
    assert pending_flag.status == DuplicateFlag.Status.CONFIRMED
    assert pending_flag.user_decision_at is not None
    assert b"No pending duplicate flags" in resp.content


def test_duplicates_reject(admin_client, pending_flag):
    admin_client.post("/duplicates/", {"flag_id": pending_flag.pk, "decision": "reject"})
    pending_flag.refresh_from_db()
    assert pending_flag.status == DuplicateFlag.Status.REJECTED


# --- sites (D4) ---

def test_sites_toggle_disables(admin_client, db):
    s = Site.objects.create(name="Hakim", base_url="https://h", platform=Platform.TOKKO, enabled=True)
    resp = admin_client.post("/sites/", {"site_id": s.pk}, follow=True)
    assert resp.status_code == 200
    s.refresh_from_db()
    assert s.enabled is False


def test_run_watch_skips_disabled_site(admin_client, db):
    # A disabled site must not be crawled (no network, no observations).
    Site.objects.create(name="Hakim", base_url="https://h", platform=Platform.TOKKO, enabled=False)
    call_command("run_watch", "--no-fx", "--no-alerts")
    assert Observation.objects.count() == 0


def test_run_watch_shares_one_fetcher_across_sites(db, monkeypatch):
    # One fetcher must span the whole run so its >=5s throttle applies across
    # sites (the hard cross-agency rule for the shared xintelapi.com.ar host).
    from watcher.management.commands import run_watch as rw
    from watcher.services.ingest import RunReport

    Site.objects.create(name="A", base_url="https://a", platform=Platform.TOKKO, enabled=True)
    Site.objects.create(name="B", base_url="https://b", platform=Platform.PIXEL, enabled=True)

    class FakeFetcher:
        closed = False
        def close(self):
            self.closed = True

    the_fetcher = FakeFetcher()
    monkeypatch.setattr(rw, "build_fetcher", lambda: the_fetcher)
    seen = []
    monkeypatch.setattr(rw, "ingest_site",
                        lambda site, fx=None, fetcher=None, client=None: seen.append(fetcher) or RunReport(site=site))

    call_command("run_watch", "--no-fx", "--no-alerts")

    assert len(seen) == 2
    assert seen[0] is the_fetcher and seen[1] is the_fetcher  # same instance both sites
    assert the_fetcher.closed is True                          # closed once at the end


# --- settings (D5) ---

def test_settings_readonly_hides_secret(admin_client, db, settings):
    settings.WATCHER = {**dj_settings.WATCHER, "SMTP_USER": "u@x", "SMTP_PASSWORD": "supersecret"}
    resp = admin_client.get("/settings/")
    assert resp.status_code == 200
    assert b"supersecret" not in resp.content
    assert b"configured" in resp.content


def test_settings_shows_real_values(admin_client, db, settings):
    settings.WATCHER = {
        **dj_settings.WATCHER, "NOTIFIER": "email", "STALE_HOURS": 24,
        "FX_STALE_DAYS": 3, "HEARTBEAT_ENABLED": True,
    }
    body = admin_client.get("/settings/").content.decode()
    assert "Self-email" in body                 # human-readable notifier
    assert "24 h" in body                        # staleness threshold value
    assert "older than 3 days" in body           # FX-unavailable threshold value
    assert "enabled" in body                     # heartbeat state
    assert "Cadence is set by your Windows Task Scheduler" in body  # cadence clarified
