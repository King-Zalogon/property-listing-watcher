"""Issues #128/#129: one agency is one site whatever its URL looks like, and a flood of duplicate flags is
announced once."""
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from watcher.models import (
    Currency,
    DuplicateFlag,
    Listing,
    Notification,
    Observation,
    Operation,
    Platform,
    Site,
)
from watcher.notify.base import Notifier
from watcher.services import alerts
from watcher.services.site_identity import find_existing_site, site_key

from .test_add_sites_batch import _run


@pytest.mark.parametrize("a,b", [
    ("https://laurenzanomatias.com.ar", "https://www.laurenzanomatias.com.ar"),
    ("https://x.com.ar/", "https://x.com.ar"),
    ("http://X.COM.ar", "https://x.com.ar"),
    ("https://www.x.com.ar/", "http://x.com.ar"),
])
def test_urls_that_differ_only_by_www_scheme_case_or_slash_are_one_site(a, b):
    assert site_key(a) == site_key(b) != ""


@pytest.mark.parametrize("a,b", [
    ("https://x.com.ar", "https://y.com.ar"),
    ("https://x.com.ar", "https://shop.x.com.ar"),
    ("https://x.com.ar/venta", "https://x.com.ar/alquiler"),
])
def test_different_hosts_or_paths_are_different_sites(a, b):
    assert site_key(a) != site_key(b)


def test_a_url_without_a_host_has_no_identity():
    assert site_key("") == "" and site_key("not a url") == ""


@pytest.mark.django_db
def test_find_existing_site_matches_across_www():
    stored = Site.objects.create(name="old", base_url="https://www.laurenzanomatias.com.ar", platform=Platform.TOKKO)
    assert find_existing_site("https://laurenzanomatias.com.ar") == stored
    assert find_existing_site("http://LaurenzanoMatias.com.ar/") == stored
    assert find_existing_site("https://dlaurenzano.com") is None
    assert find_existing_site("") is None


@pytest.mark.django_db
def test_batch_skips_a_site_stored_under_its_www_host(monkeypatch, tmp_path):
    Site.objects.create(name="laurenzanomatias.com.ar", base_url="https://www.laurenzanomatias.com.ar",
                        platform=Platform.TOKKO)
    out = _run(monkeypatch, {}, [{"name": "Laurenzano Matias", "url": "https://laurenzanomatias.com.ar",
                                  "platform_hint": "tokko"}], tmp_path, auto_approve=True)
    assert "[     skipped] Laurenzano Matias" in out and "already exists" in out
    assert Site.objects.count() == 1                     # not a second copy of the same agency


@pytest.mark.django_db
def test_add_site_refuses_a_site_stored_under_another_host_form():
    Site.objects.create(name="x", base_url="https://www.x.com.ar", platform=Platform.TOKKO)
    with pytest.raises(CommandError, match="already exists"):
        call_command("add_site", "http://X.com.ar/", stdout=StringIO())


# --- #129: a flood of duplicate flags is one line ---------------------------------------------------

class _Recording(Notifier):
    def __init__(self):
        self.sends = []

    def send(self, subject, items):
        self.sends.append((subject, list(items)))


@pytest.fixture
def two_sites(db):
    return (Site.objects.create(name="A", base_url="https://a.example", platform="tokko"),
            Site.objects.create(name="B", base_url="https://b.example", platform="tokko"))


def _flags(sites, n, start=0):
    a, b = sites
    for i in range(start, start + n):
        la = Listing.objects.create(site=a, publication_id=f"a{i}", canonical_url=f"https://a.example/{i}",
                                    operation_type=Operation.SALE, property_type="Departamento",
                                    neighborhood="Belgrano", address_block=f"Calle {i}")
        lb = Listing.objects.create(site=b, publication_id=f"b{i}", canonical_url=f"https://b.example/{i}",
                                    operation_type=Operation.SALE, property_type="Departamento",
                                    neighborhood="Belgrano", address_block=f"Calle {i}")
        for li in (la, lb):
            Observation.objects.create(listing=li, native_price=Decimal("90000"), native_currency=Currency.USD,
                                       total_m2=Decimal("50"), surface_kind="total")
        DuplicateFlag.objects.create(listing_a=la, listing_b=lb, match_reason="same address")


def test_a_flood_of_duplicate_flags_is_one_notification_and_never_repeats(two_sites):
    _flags(two_sites, 40)
    n = _Recording()
    assert alerts.run_alerts([], notifier=n) == 40
    [(subject, items)] = n.sends
    assert subject == "Property Watcher: 40 possible duplicates to review"
    assert len(items) == 1 and items[0].app_url.endswith("/duplicates/")
    assert Notification.objects.filter(kind="duplicate").count() == 40       # every flag recorded
    again = _Recording()
    assert alerts.run_alerts([], notifier=again) == 0 and again.sends == []
    _flags(two_sites, 1, start=100)                                           # a new flag later still alerts
    one_more = _Recording()
    assert alerts.run_alerts([], notifier=one_more) == 1
    assert one_more.sends[0][0] == "Property Watcher: 1 possible duplicate to review"


def test_matches_and_duplicates_share_one_notification(two_sites):
    from watcher.models import SearchCriteria

    SearchCriteria.objects.create(name="v", neighborhoods=["Belgrano"], price_min=45000, price_max=95000, m2_min=35)
    _flags(two_sites, 12)
    n = _Recording()
    alerts.run_alerts([], notifier=n)
    [(subject, items)] = n.sends
    assert subject == "Property Watcher: 24 new matches, 12 possible duplicates to review"   # counts, nothing swallowed
    assert len(items) == 1 and items[0].app_url.endswith("/")
