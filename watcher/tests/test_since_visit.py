"""'Since your last visit' summary on Matches."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from watcher.models import Listing, Observation

pytestmark = pytest.mark.django_db


def _set_last_visit(client, when):
    session = client.session
    session["matches_last_visit"] = when.isoformat()
    session.save()


def test_first_visit_shows_no_summary(admin_client, match_world):
    body = admin_client.get("/").content.decode()
    assert "Since your last visit" not in body
    assert "Nothing new since" not in body


def test_new_listing_since_last_visit(admin_client, match_world):
    _set_last_visit(admin_client, timezone.now() - timedelta(days=10))  # match_world is 5 days old
    body = admin_client.get("/").content.decode()
    assert "Since your last visit" in body and "1 new" in body
    assert "since-row" in body


def test_price_drop_since_last_visit(admin_client, match_world):
    Listing.objects.filter(pk=match_world.pk).update(first_seen=timezone.now() - timedelta(days=30))
    _set_last_visit(admin_client, timezone.now() - timedelta(days=2))
    Observation.objects.create(listing=match_world, native_price=Decimal("55000"), native_currency="USD",
                               total_m2=Decimal("47"), surface_kind="total")
    body = admin_client.get("/").content.decode()
    assert "1 price drop" in body and "new</strong>" not in body


def test_reload_within_gap_keeps_summary(admin_client, match_world):
    _set_last_visit(admin_client, timezone.now() - timedelta(days=10))
    admin_client.get("/")
    body = admin_client.get("/").content.decode()     # a quick reload is the same visit
    assert "1 new" in body


def test_nothing_new_message_and_changed_filter(admin_client, match_world):
    _set_last_visit(admin_client, timezone.now() - timedelta(hours=1))
    body = admin_client.get("/").content.decode()
    assert "Nothing new since your last visit" in body
    body = admin_client.get("/?changed=1").content.decode()
    assert f'href="/listing/{match_world.pk}/"' not in body   # filtered to changes only


def test_dismissed_listing_not_counted(admin_client, match_world):
    Listing.objects.filter(pk=match_world.pk).update(dismissed_at=timezone.now())
    _set_last_visit(admin_client, timezone.now() - timedelta(days=10))
    assert "Nothing new since your last visit" in admin_client.get("/").content.decode()
