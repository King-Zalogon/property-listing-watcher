"""Alerting: each trigger fires once, idempotently; email path mocked."""
from decimal import Decimal

import pytest
from django.conf import settings

from watcher.models import (
    Currency,
    Listing,
    ListingStatus,
    Observation,
    Operation,
    SearchCriteria,
    Site,
)
from watcher.notify import AlertItem
from watcher.notify.base import Notifier
from watcher.notify.email import EmailNotifier
from watcher.services.alerts import run_alerts
from watcher.services.changes import detect_price_change
from watcher.services.ingest import RunReport


class Recording(Notifier):
    def __init__(self):
        self.sends = []

    def send(self, subject, items):
        self.sends.append((subject, list(items)))


@pytest.fixture
def world(db):
    SearchCriteria.objects.create(
        name="v1", enabled=True, neighborhoods=["Villa Urquiza"],
        operation_type=Operation.SALE, price_currency=Currency.USD,
        price_min=45000, price_max=80000, m2_min=35,
    )
    return Site.objects.create(name="Hakim", base_url="https://h", platform="tokko")


def _match(site, pid, price=60000, status=ListingStatus.ACTIVE):
    listing = Listing.objects.create(
        site=site, publication_id=pid, canonical_url=f"https://h/{pid}",
        operation_type=Operation.SALE, property_type="Departamento",
        neighborhood="Villa Urquiza", address_block="Giribone 2300", status=status,
    )
    Observation.objects.create(
        listing=listing, native_price=Decimal(price), native_currency=Currency.USD,
        total_m2=Decimal("50"), surface_kind="total", rooms=2,
    )
    return listing


def test_new_match_alerts_exactly_once(world):
    _match(world, "1")
    n = Recording()
    assert run_alerts([], notifier=n) == 1
    assert len(n.sends) == 1 and len(n.sends[0][1]) == 1
    assert n.sends[0][1][0].kind == "new_match"
    # second run: nothing new
    n2 = Recording()
    assert run_alerts([], notifier=n2) == 0
    assert n2.sends == []


def test_price_drop_alerts_once(world):
    listing = _match(world, "1", price=79000)
    run_alerts([], notifier=Recording())  # consume the new_match alert
    Observation.objects.create(
        listing=listing, native_price=Decimal("70000"), native_currency=Currency.USD,
        total_m2=Decimal("50"), surface_kind="total", rooms=2,
    )
    report = RunReport(site=world)
    report.price_changes = [detect_price_change(listing)]
    n = Recording()
    assert run_alerts([report], notifier=n) == 1
    assert n.sends[0][1][0].kind == "price_drop"
    # idempotent: same drop again -> nothing
    assert run_alerts([report], notifier=Recording()) == 0


def test_reopened_alerts_once(world):
    listing = _match(world, "1")
    run_alerts([], notifier=Recording())  # consume new_match
    report = RunReport(site=world)
    report.reopened = [listing]
    n = Recording()
    assert run_alerts([report], notifier=n) == 1
    assert n.sends[0][1][0].kind == "reopened"


def test_two_distinct_price_drops_alert_twice(world):
    listing = _match(world, "1", price=79000)
    run_alerts([], notifier=Recording())  # consume new_match

    def drop_to(price):
        Observation.objects.create(
            listing=listing, native_price=Decimal(price), native_currency=Currency.USD,
            total_m2=Decimal("50"), surface_kind="total", rooms=2,
        )
        rep = RunReport(site=world)
        rep.price_changes = [detect_price_change(listing)]
        return rep

    assert run_alerts([drop_to("70000")], notifier=Recording()) == 1
    assert run_alerts([drop_to("65000")], notifier=Recording()) == 1  # distinct drop -> alerts again


def test_listing_rematch_realerts(world):
    listing = _match(world, "1", price=60000)
    assert run_alerts([], notifier=Recording()) == 1  # new_match

    # leaves the band -> no alert, and the new_match record resets
    Observation.objects.create(
        listing=listing, native_price=Decimal("200000"), native_currency=Currency.USD,
        total_m2=Decimal("50"), surface_kind="total", rooms=2,
    )
    assert run_alerts([], notifier=Recording()) == 0

    # re-enters the band -> alerts again
    Observation.objects.create(
        listing=listing, native_price=Decimal("60000"), native_currency=Currency.USD,
        total_m2=Decimal("50"), surface_kind="total", rooms=2,
    )
    n = Recording()
    assert run_alerts([], notifier=n) == 1
    assert n.sends[0][1][0].kind == "new_match"


def test_non_matching_listing_does_not_alert(world):
    _match(world, "1", price=200000)  # above 80k cap -> not a match
    n = Recording()
    assert run_alerts([], notifier=n) == 0


def test_email_notifier_uses_smtp(monkeypatch, world):
    captured = {}

    class FakeSMTP:
        def __init__(self, host, port):
            captured["host"] = host
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def login(self, u, p):
            captured["login"] = (u, p)
        def send_message(self, msg):
            captured["to"] = msg["To"]

    monkeypatch.setattr("smtplib.SMTP_SSL", FakeSMTP)
    monkeypatch.setitem(settings.WATCHER, "SMTP_USER", "u@x")
    monkeypatch.setitem(settings.WATCHER, "SMTP_PASSWORD", "pw")
    monkeypatch.setitem(settings.WATCHER, "ALERT_TO", "to@x")

    EmailNotifier().send("subj", [AlertItem("new_match", "t", "d", "https://h/1")])
    assert captured["login"] == ("u@x", "pw")
    assert captured["to"] == "to@x"
    assert captured["host"] == settings.WATCHER["SMTP_HOST"]


def test_match_alert_links_app_page_and_groups_price(world, monkeypatch):
    monkeypatch.setitem(settings.WATCHER, "APP_URL", "http://127.0.0.1:8000")
    listing = _match(world, "1", price=78500)
    n = Recording()
    run_alerts([], notifier=n)
    item = n.sends[0][1][0]
    assert "USD 78.500" in item.title
    assert item.url == "https://h/1"
    assert item.app_url == f"http://127.0.0.1:8000/listing/{listing.pk}/"


def test_dismissed_listing_does_not_alert_new_match(world):
    from django.utils import timezone
    listing = _match(world, "1")
    Listing.objects.filter(pk=listing.pk).update(dismissed_at=timezone.now())
    assert run_alerts([], notifier=Recording()) == 0


def test_duplicate_alert_names_address_and_sites(world):
    from watcher.models import DuplicateFlag
    other = Site.objects.create(name="Mandia", base_url="https://m", platform="pixel")
    a = _match(world, "1", price=90000)          # out of band: no new_match noise
    b = _match(other, "2", price=90000)
    DuplicateFlag.objects.create(listing_a=a, listing_b=b, match_reason="same block")
    n = Recording()
    run_alerts([], notifier=n)
    [item] = [i for i in n.sends[0][1] if i.kind == "duplicate"]
    assert item.title == "DUPLICATE to review: Giribone 2300 (Hakim ~ Mandia)"
    assert item.app_url.endswith("/duplicates/")


def test_email_body_includes_source_and_app_links(monkeypatch):
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def login(self, u, p):
            pass
        def send_message(self, msg):
            sent["body"] = msg.get_content()

    monkeypatch.setattr("smtplib.SMTP_SSL", FakeSMTP)
    monkeypatch.setitem(settings.WATCHER, "SMTP_USER", "u@x")
    monkeypatch.setitem(settings.WATCHER, "SMTP_PASSWORD", "pw")
    EmailNotifier().send("subj", [AlertItem("new_match", "t", "d", "https://h/1",
                                            app_url="http://127.0.0.1:8000/listing/1/")])
    assert "Source: https://h/1" in sent["body"]
    assert "In the app: http://127.0.0.1:8000/listing/1/" in sent["body"]
