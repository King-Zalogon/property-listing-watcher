"""Multiple saved searches: criteria tabs, add/duplicate/delete, and the
Matches page labelling/filtering by search."""
from decimal import Decimal

import pytest

from watcher.models import Currency, Operation, SearchCriteria
from watcher.services.matching import all_matches

pytestmark = pytest.mark.django_db


def _form(**over):
    data = {"name": "", "enabled": "on", "neighborhoods": "Villa Urquiza", "operation_type": "sale",
            "price_currency": "USD", "price_min": "", "price_max": "", "m2_min": "",
            "property_types": "", "rooms_min": "", "rooms_max": ""}
    data.update(over)
    return data


def test_listing_matching_two_searches_names_both(match_world):
    SearchCriteria.objects.create(name="cheap", neighborhoods=["Villa Urquiza"],
                                  operation_type=Operation.SALE, price_currency=Currency.USD,
                                  price_max=Decimal("65000"))
    [m] = all_matches()
    assert m.searches == ["vu", "cheap"]


def test_matches_search_filter_and_tag(admin_client, match_world):
    other = SearchCriteria.objects.create(name="Belgrano only", neighborhoods=["Belgrano"],
                                          operation_type=Operation.SALE)
    body = admin_client.get("/").content.decode()
    assert "All searches" in body                  # selector shows with 2+ searches
    assert "🔎 vu" in body                         # matches only one of the two searches
    body = admin_client.get(f"/?search={other.pk}").content.decode()
    assert f'href="/listing/{match_world.pk}/"' not in body


def test_criteria_tabs_and_edit_selected(admin_client, match_world):
    second = SearchCriteria.objects.create(name="Second", neighborhoods=["Coghlan"])
    body = admin_client.get(f"/criteria/?id={second.pk}").content.decode()
    assert "Second" in body and "vu" in body       # both tabs listed
    assert 'value="Coghlan"' in body               # editing the selected one
    resp = admin_client.post(f"/criteria/?id={second.pk}",
                             _form(name="Coghlan 2", neighborhoods="Coghlan"))
    assert resp.url == f"/criteria/?id={second.pk}"
    second.refresh_from_db()
    assert second.name == "Coghlan 2"
    assert SearchCriteria.objects.get(name="vu").neighborhoods == ["Villa Urquiza"]  # untouched


def test_blank_name_keeps_current_name(admin_client, match_world):
    admin_client.post("/criteria/", _form(name=""))
    assert SearchCriteria.objects.filter(name="vu").exists()


def test_add_and_duplicate_start_disabled(admin_client, match_world):
    vu = SearchCriteria.objects.get(name="vu")
    admin_client.post("/criteria/add/", {"copy_from": vu.pk})
    copy = SearchCriteria.objects.get(name="vu (copy)")
    assert copy.enabled is False and copy.neighborhoods == ["Villa Urquiza"]
    resp = admin_client.post("/criteria/add/")
    new = SearchCriteria.objects.get(name="New search")
    assert new.enabled is False
    assert resp.url == f"/criteria/?id={new.pk}"
    assert len(all_matches()) == 1                 # disabled copies add nothing


def test_delete_search(admin_client, match_world):
    vu = SearchCriteria.objects.get(name="vu")
    admin_client.post("/criteria/delete/", {"id": vu.pk})
    assert not SearchCriteria.objects.exists()
    body = admin_client.get("/criteria/").content.decode()
    assert "No saved searches yet" in body


def test_criteria_mutations_require_post_and_login(client, admin_client, match_world):
    assert admin_client.get("/criteria/add/").status_code == 302
    assert client.post("/criteria/add/").status_code == 302
    assert SearchCriteria.objects.count() == 1


def test_no_tag_when_listing_matches_every_search(admin_client, match_world):
    SearchCriteria.objects.create(name="also", neighborhoods=["Villa Urquiza"],
                                  operation_type=Operation.SALE)
    assert "🔎" not in admin_client.get("/").content.decode()
