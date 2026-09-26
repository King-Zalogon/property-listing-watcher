"""Triage: dismiss / restore / notes, Matches filters + sorting, and the
"a dismissed listing comes back when its price drops" ingest rule."""
import pytest
from django.utils import timezone

from watcher.services.matching import all_matches, triage
from watcher.tests.test_first_seen_and_seen import _ingest_with, _price_pl

pytestmark = pytest.mark.django_db


def _post(client, listing, action, **extra):
    return client.post("/listing/triage/", {"listing_id": listing.pk, "action": action, **extra})


def test_dismiss_hides_from_open_and_restore_brings_back(admin_client, match_world):
    _post(admin_client, match_world, "dismiss")
    match_world.refresh_from_db()
    assert match_world.dismissed_at is not None

    row_link = f'href="/listing/{match_world.pk}/"'
    body = admin_client.get("/").content.decode()
    assert row_link not in body
    assert "Dismissed (1)" in body
    assert "Every match is dismissed" in body

    body = admin_client.get("/?show=dismissed").content.decode()
    assert row_link in body
    assert 'value="restore"' in body

    _post(admin_client, match_world, "restore")
    match_world.refresh_from_db()
    assert match_world.dismissed_at is None


def test_note_saved_and_shown(admin_client, match_world):
    _post(admin_client, match_world, "note", note="  call agent Monday  ")
    match_world.refresh_from_db()
    assert match_world.note == "call agent Monday"
    assert "call agent Monday" in admin_client.get("/").content.decode()
    assert "call agent Monday" in admin_client.get(f"/listing/{match_world.pk}/").content.decode()


def test_triage_redirects_to_same_host_next_only(admin_client, match_world):
    resp = _post(admin_client, match_world, "dismiss", next="/?show=open&sort=price")
    assert resp.url == "/?show=open&sort=price"
    resp = _post(admin_client, match_world, "restore", next="https://evil.example/")
    assert resp.url == "/"


def test_triage_requires_login_and_post(client, admin_client, match_world):
    assert _post(client, match_world, "dismiss").status_code == 302
    match_world.refresh_from_db()
    assert match_world.dismissed_at is None
    assert admin_client.get("/listing/triage/").status_code == 302


def test_hide_seen_filter(admin_client, match_world):
    match_world.seen = True
    match_world.save(update_fields=["seen"])
    body = admin_client.get("/?hide_seen=1").content.decode()
    assert f'href="/listing/{match_world.pk}/"' not in body
    assert "Everything open is marked seen" in body


def test_triage_sorts(match_world):
    from datetime import timedelta
    from decimal import Decimal as D
    from types import SimpleNamespace as NS
    now = timezone.now()
    a = NS(dismissed=False, seen=False, cost_per_m2=D("1500"), usd_price=D("60000"),
           first_seen=now - timedelta(days=3), observation=NS(match_m2=D("40")))
    b = NS(dismissed=False, seen=False, cost_per_m2=D("1200"), usd_price=D("70000"),
           first_seen=now - timedelta(days=1), observation=NS(match_m2=D("58")))
    c = NS(dismissed=False, seen=False, cost_per_m2=None, usd_price=None,
           first_seen=now - timedelta(days=9), observation=NS(match_m2=None))
    assert triage([a, b, c], sort="cost_m2")[0] == [b, a, c]
    assert triage([a, b, c], sort="price")[0] == [a, b, c]
    assert triage([a, b, c], sort="newest")[0] == [b, a, c]
    assert triage([a, b, c], sort="m2")[0] == [b, a, c]
    assert triage([a, b, c], sort="bogus")[0] == [b, a, c]   # falls back to cost/m²


def test_price_drop_restores_dismissed(match_world, monkeypatch):
    match_world.dismissed_at = timezone.now()
    match_world.save(update_fields=["dismissed_at"])
    report = _ingest_with(monkeypatch, match_world.site, [_price_pl("55000")])  # 60000 -> 55000
    match_world.refresh_from_db()
    assert match_world.dismissed_at is None
    assert report.restored == [match_world]
    assert not all_matches()[0].dismissed


def test_price_rise_keeps_dismissed(match_world, monkeypatch):
    match_world.dismissed_at = timezone.now()
    match_world.save(update_fields=["dismissed_at"])
    _ingest_with(monkeypatch, match_world.site, [_price_pl("65000")])
    match_world.refresh_from_db()
    assert match_world.dismissed_at is not None
