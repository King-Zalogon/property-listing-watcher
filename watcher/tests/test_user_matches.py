"""Issue #160: each person's matches (user_matches) are computed in the sync step, and the user-independent
derived fields (new, price change, area comparison) ride on every active listing."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from watcher.cloud.client import CloudError
from watcher.cloud.sync import SyncReport, listing_rows, push, push_user_matches, user_match_sets
from watcher.models import Currency, Listing, Observation, Operation, SearchCriteria
from watcher.services.matching import _candidates, all_matches, merge_matches

from .test_criteria_sync import OTHER, OWNER, FakeCloud, _web_row


@pytest.fixture(autouse=True)
def owner_settings(settings):
    settings.WATCHER = {**settings.WATCHER, "OWNER_EMAIL": "owner@example.com", "VIEWER_EMAILS": []}


class MatchCloud(FakeCloud):
    """FakeCloud plus a user_matches table (select / upsert on (user_id, listing_id) / delete by filter)."""

    def __init__(self, owner=OWNER):
        super().__init__(owner)
        self.tables["user_matches"] = {}
        self.match_deletes = 0

    def select(self, table, params=None):
        if table == "user_matches":
            return [dict(r) for r in self.tables["user_matches"].values()]
        return super().select(table, params)

    def delete(self, table, filters):
        if table != "user_matches":
            return super().delete(table, filters)
        user = filters["user_id"][3:]
        ids = {int(x) for x in filters["listing_id"][4:-1].split(",")}
        for key in [k for k in self.tables["user_matches"] if k[0] == user and k[1] in ids]:
            del self.tables["user_matches"][key]
            self.match_deletes += 1


def _rows(cloud):
    return {k: tuple(v["searches"]) for k, v in cloud.tables["user_matches"].items()}


def test_owner_and_other_people_get_their_own_matches(match_world):
    cloud = MatchCloud()
    cloud.tables["search_criteria"][-1] = _web_row(-1, user_id=OTHER, name="Ana: Villa Urquiza cheap",
                                                   price_max=70000)
    cloud.tables["search_criteria"][-2] = _web_row(-2, user_id=OTHER, name="Ana: Belgrano", neighborhoods=["Belgrano"])
    assert push_user_matches(cloud, SyncReport()) == 2
    assert _rows(cloud) == {(OWNER, match_world.id): ("vu",),
                            (OTHER, match_world.id): ("Ana: Villa Urquiza cheap",)}


def test_a_person_whose_search_matches_nothing_gets_no_rows(match_world):
    cloud = MatchCloud()
    cloud.tables["search_criteria"][-1] = _web_row(-1, user_id=OTHER, neighborhoods=["Belgrano"])
    push_user_matches(cloud, SyncReport())
    assert set(_rows(cloud)) == {(OWNER, match_world.id)}


def test_a_second_push_writes_nothing_and_a_change_rewrites_only_that_row(match_world):
    cloud = MatchCloud()
    cloud.tables["search_criteria"][-1] = _web_row(-1, user_id=OTHER, name="first", price_max=70000)
    push_user_matches(cloud, SyncReport())
    assert push_user_matches(cloud, SyncReport()) == 0
    cloud.tables["search_criteria"][-1]["name"] = "renamed"
    assert push_user_matches(cloud, SyncReport()) == 1
    assert _rows(cloud)[(OTHER, match_world.id)] == ("renamed",) and _rows(cloud)[(OWNER, match_world.id)] == ("vu",)


def test_rows_are_deleted_when_a_listing_stops_matching_or_a_person_drops_every_search(match_world):
    cloud = MatchCloud()
    cloud.tables["search_criteria"][-1] = _web_row(-1, user_id=OTHER, price_max=70000)
    push_user_matches(cloud, SyncReport())
    cloud.tables["search_criteria"][-1]["price_max"] = 50000       # the listing (60000) no longer fits
    assert push_user_matches(cloud, SyncReport()) == 1 and (OTHER, match_world.id) not in _rows(cloud)
    SearchCriteria.objects.all().delete()                           # the owner drops every search
    push_user_matches(cloud, SyncReport())
    assert _rows(cloud) == {}


def test_an_unresolved_owner_computes_and_deletes_nothing(match_world):
    cloud = MatchCloud(owner=None)
    cloud.tables["user_matches"][(OTHER, 1)] = {"user_id": OTHER, "listing_id": 1, "searches": ["x"]}
    report = SyncReport()
    assert push_user_matches(cloud, report) == 0
    assert (OTHER, 1) in cloud.tables["user_matches"] and any("owner not resolved" in w for w in report.warnings)


def test_a_cloud_without_the_table_only_warns(match_world):
    class NoTable(MatchCloud):
        def select(self, table, params=None):
            if table == "user_matches":
                raise CloudError("GET /user_matches: HTTP 404 relation does not exist")
            return super().select(table, params)

    report = SyncReport()
    assert push_user_matches(NoTable(), report) == 0
    assert any("user matches not pushed" in w for w in report.warnings)


def test_push_reports_user_matches(match_world):
    report = push(MatchCloud(), SyncReport())
    assert report.pushed["user_matches"] == 1


def test_merge_matches_is_what_all_matches_does(match_world):
    assert [(m.listing.id, m.searches) for m in all_matches()] == [
        (m.listing.id, m.searches)
        for m in merge_matches(SearchCriteria.objects.filter(enabled=True).order_by("id"), _candidates())]


def test_user_match_sets_contain_names_per_person(match_world):
    cloud = MatchCloud()
    cloud.tables["search_criteria"][-1] = _web_row(-1, user_id=OTHER, name="Ana", price_max=70000)
    assert user_match_sets(cloud) == {OWNER: {match_world.id: ["vu"]}, OTHER: {match_world.id: ["Ana"]}}


def test_every_active_listing_carries_its_derived_fields_not_only_the_owners_matches(match_world):
    # A listing no search matches (too expensive), seen at two prices: it still reports its price drop.
    pricey = Listing.objects.create(
        site=match_world.site, publication_id="77", canonical_url="https://x/p/77", operation_type=Operation.SALE,
        property_type="Departamento", neighborhood="Belgrano", address_block="Otra 1",
        first_seen=timezone.now() - timedelta(days=9))
    for days, price in ((3, "200000"), (0, "180000")):
        Observation.objects.create(listing=pricey, native_price=Decimal(price), native_currency=Currency.USD,
                                   total_m2=Decimal("60"), surface_kind="total",
                                   scraped_at=timezone.now() - timedelta(days=days))
    full, _gone = listing_rows()
    rows = {r["id"]: r for r in full}
    assert rows[match_world.id]["is_match"] is True and rows[pricey.id]["is_match"] is False
    assert rows[pricey.id]["price_change_pct"] == pytest.approx(-10.0)
    assert rows[pricey.id]["is_new"] is False
