"""Issue #110: the search criteria (the filters) sync both ways with the web viewer.

Runs against an in-memory stand-in for the cloud client, so it needs no emulator; the real RLS,
CHECK constraints and PostgREST behavior are covered in test_cloud.py (CI)."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from watcher.cloud.client import CloudError
from watcher.cloud.sync import (
    MAX_SEARCHES_PER_USER,
    SyncReport,
    criteria_rows,
    other_users_searches,
    pull_criteria,
    push,
)
from watcher.models import Operation, SearchCriteria

OWNER = "00000000-0000-0000-0000-0000000000a1"
OTHER = "00000000-0000-0000-0000-0000000000b2"


@pytest.fixture(autouse=True)
def owner_settings(settings):
    settings.WATCHER = {**settings.WATCHER, "OWNER_EMAIL": "owner@example.com", "VIEWER_EMAILS": []}


class FakeCloud:
    """Just enough of CloudClient for the per-person tables (select / upsert / delete / rpc)."""

    def __init__(self, owner=OWNER):
        self.tables = {"search_criteria": {}}
        self.deleted = []
        self.owner = owner

    def rpc(self, function, params=None):
        assert function == "user_id_for_email"
        return self.owner if params["p_email"] == "owner@example.com" else None

    def select(self, table, params=None):
        rows = list(self.tables.get(table, {}).values())
        params = params or {}
        if params.get("user_id", "").startswith("eq."):
            rows = [r for r in rows if r.get("user_id") == params["user_id"][3:]]
        if params.get("user_id", "").startswith("neq."):
            rows = [r for r in rows if r.get("user_id") != params["user_id"][4:]]
        if params.get("id") == "gt.0":
            rows = [r for r in rows if r["id"] > 0]
        if "select" in params and params["select"] != "*":
            keep = params["select"].split(",")
            rows = [{k: r[k] for k in keep} for r in rows]
        return sorted(rows, key=lambda r: r.get("updated_at", "")) if params.get("order") else rows

    def upsert(self, table, rows, on_conflict="id"):
        rows = list(rows)
        for row in rows:
            key = tuple(row[c] for c in on_conflict.split(",")) if "," in on_conflict else row[on_conflict]
            self.tables.setdefault(table, {})[key] = row
        return len(rows)

    def delete(self, table, filters):
        spec = filters["id"]
        if spec.startswith("eq."):
            ids = [int(spec[3:])]
        else:
            ids = [int(x) for x in spec[spec.index("(") + 1:-1].split(",")]
        for i in ids:
            self.tables[table].pop(i, None)
            self.deleted.append(i)

    # other tables the push touches are not under test
    def insert(self, *a, **k):
        return 0

    def update(self, *a, **k):
        return None


def _web_row(rid, **kw):
    row = {"id": rid, "user_id": OWNER, "name": "Web search", "enabled": True, "neighborhoods": ["Villa Urquiza"],
           "operation_type": "sale", "price_currency": "USD", "price_min": 45000, "price_max": 80000,
           "m2_min": 35, "m2_max": None, "property_types": [], "rooms_min": None, "rooms_max": None,
           "deleted": False, "updated_at": timezone.now().isoformat()}
    row.update(kw)
    return row


@pytest.fixture
def search(db):
    return SearchCriteria.objects.create(
        name="v1", neighborhoods=["Villa Urquiza"], price_min=45000, price_max=80000, m2_min=35)


def test_rows_mirror_the_local_search(search):
    row = next(criteria_rows())
    assert row["id"] == search.id and row["name"] == "v1" and row["neighborhoods"] == ["Villa Urquiza"]
    assert row["price_min"] == "45000.00" and row["deleted"] is False


def test_an_inconsistent_local_row_cannot_abort_the_sync(db):
    SearchCriteria.objects.create(name="", price_min=90000, price_max=10000, rooms_min=5, rooms_max=2,
                                  neighborhoods=["x"] * 80)
    row = next(criteria_rows())
    assert row["name"] == "My search"                       # cloud CHECK: 1..120 chars
    assert row["price_max"] is None and row["rooms_max"] is None   # cloud CHECK: max >= min
    assert len(row["neighborhoods"]) == 50


def test_newer_web_edit_updates_the_local_search(search):
    cloud = FakeCloud()
    later = (timezone.now() + timedelta(minutes=5)).isoformat()
    cloud.tables["search_criteria"][search.id] = _web_row(
        search.id, name="Cheaper", price_max=70000, enabled=False, neighborhoods=["Belgrano", "Núñez"],
        updated_at=later)
    report = pull_criteria(cloud)
    search.refresh_from_db()
    assert report.applied_criteria == 1
    assert (search.name, search.price_max, search.enabled) == ("Cheaper", Decimal("70000"), False)
    assert search.neighborhoods == ["Belgrano", "Núñez"]


def test_older_web_edit_does_not_overwrite_a_newer_local_one(search):
    cloud = FakeCloud()
    earlier = (timezone.now() - timedelta(minutes=5)).isoformat()
    cloud.tables["search_criteria"][search.id] = _web_row(search.id, name="Stale", updated_at=earlier)
    report = pull_criteria(cloud)
    search.refresh_from_db()
    assert report.applied_criteria == 0 and search.name == "v1"


def test_search_created_on_the_web_is_imported_once_and_its_cloud_row_removed(db):
    cloud = FakeCloud()
    cloud.tables["search_criteria"][-1] = _web_row(-1, name="Rentals", operation_type="rent",
                                                   price_currency="ARS", rooms_min=2)
    report = pull_criteria(cloud)
    created = SearchCriteria.objects.get()
    assert report.imported_criteria == 1
    assert (created.name, created.operation_type, created.price_currency, created.rooms_min) == (
        "Rentals", Operation.RENT, "ARS", 2)
    assert created.id > 0 and -1 not in cloud.tables["search_criteria"]
    pull_criteria(cloud)                                     # nothing left to import
    assert SearchCriteria.objects.count() == 1


def test_web_delete_removes_the_local_search_and_the_cloud_row(search):
    cloud = FakeCloud()
    cloud.tables["search_criteria"][search.id] = _web_row(search.id, deleted=True)
    pull_criteria(cloud)
    assert not SearchCriteria.objects.filter(pk=search.id).exists()
    assert search.id not in cloud.tables["search_criteria"]


def test_web_values_are_sanitised_on_import(db):
    cloud = FakeCloud()
    cloud.tables["search_criteria"][-2] = _web_row(
        -2, name="  ", operation_type="barter", price_currency="EUR", neighborhoods=[" Belgrano ", "", None])
    pull_criteria(cloud)
    c = SearchCriteria.objects.get()
    assert c.name == "My search" and c.operation_type == Operation.SALE and c.price_currency == "USD"
    assert c.neighborhoods == ["Belgrano"]


def test_push_publishes_local_searches_and_prunes_deleted_ones(search):
    cloud = FakeCloud()
    cloud.tables["search_criteria"][999] = _web_row(999)          # a search deleted on the laptop
    report = push(cloud, SyncReport())
    assert search.id in cloud.tables["search_criteria"] and 999 not in cloud.tables["search_criteria"]
    assert report.pushed["criteria"] == 1


def test_push_only_sends_searches_changed_since_the_last_push(search):
    cloud = FakeCloud()
    push(cloud, SyncReport())
    cloud.tables["search_criteria"][search.id]["name"] = "edited on the web"   # a web edit not pulled yet
    push(cloud, SyncReport())
    assert cloud.tables["search_criteria"][search.id]["name"] == "edited on the web"   # not clobbered
    search.name = "edited locally"
    search.save()
    push(cloud, SyncReport())
    assert cloud.tables["search_criteria"][search.id]["name"] == "edited locally"


def test_editing_a_search_locally_stamps_updated_at(search):
    old = timezone.now() - timedelta(hours=1)          # back-dated: two quick clock reads can tie on Windows
    SearchCriteria.objects.filter(pk=search.pk).update(updated_at=old)
    search.refresh_from_db()
    search.m2_min = 40
    search.save()
    search.refresh_from_db()
    assert search.updated_at > old
    SearchCriteria.objects.filter(pk=search.pk).update(updated_at=old)
    search.refresh_from_db()
    search.save(update_fields=["name"])                       # update_fields saves still stamp it
    search.refresh_from_db()
    assert search.updated_at > old


# --- a cloud without the criteria table (migration not applied yet) must not break the sync ---------

class _NoCriteriaTable(FakeCloud):
    def _boom(self, table):
        if table == "search_criteria":
            raise CloudError("GET /search_criteria: HTTP 404 relation does not exist")

    def select(self, table, params=None):
        self._boom(table)
        return super().select(table, params)

    def upsert(self, table, rows, on_conflict="id"):
        self._boom(table)
        return super().upsert(table, rows, on_conflict)


def test_missing_cloud_table_only_skips_the_criteria_part(search):
    cloud = _NoCriteriaTable()
    report = SyncReport()
    pull_criteria(cloud, report)
    push(cloud, report)
    assert len(report.warnings) == 3 and "not pulled" in report.warnings[0] and "not pushed" in report.warnings[1]
    assert "other people's searches not read" in report.warnings[2]
    assert "WARNING search criteria not pushed" in report.line()
    assert "triage" in report.pushed                     # the rest of the push still ran
    assert SearchCriteria.objects.get(pk=search.pk).name == "v1"


def test_a_skipped_criteria_push_is_retried_once_the_table_exists(search):
    broken = _NoCriteriaTable()
    push(broken, SyncReport())
    healthy = FakeCloud()
    report = push(healthy, SyncReport())                  # the watermark did not advance past the failure
    assert search.id in healthy.tables["search_criteria"] and report.pushed["criteria"] == 1


# --- per-person rows (Issue #156): the laptop mirrors the owner's and leaves everyone else's alone ---

def test_pushed_rows_carry_the_owners_user_id(search):
    cloud = FakeCloud()
    push(cloud, SyncReport())
    assert cloud.tables["search_criteria"][search.id]["user_id"] == OWNER


def test_pull_ignores_other_peoples_searches(search):
    cloud = FakeCloud()
    cloud.tables["search_criteria"][-7] = _web_row(-7, user_id=OTHER, name="Someone else's")
    cloud.tables["search_criteria"][search.id] = _web_row(search.id, user_id=OTHER, name="Hijack",
                                                          updated_at=(timezone.now() + timedelta(hours=1)).isoformat())
    report = pull_criteria(cloud)
    search.refresh_from_db()
    assert report.imported_criteria == 0 and report.applied_criteria == 0
    assert search.name == "v1" and not SearchCriteria.objects.filter(name="Someone else's").exists()
    assert -7 in cloud.tables["search_criteria"]                   # not imported, not deleted


def test_push_never_prunes_other_peoples_rows(search):
    cloud = FakeCloud()
    cloud.tables["search_criteria"][555] = _web_row(555, user_id=OTHER)
    push(cloud, SyncReport())
    assert 555 in cloud.tables["search_criteria"]


def test_an_unresolved_owner_skips_triage_and_criteria_and_retries_later(search):
    cloud = FakeCloud(owner=None)
    report = SyncReport()
    pull_criteria(cloud, report)
    push(cloud, report)
    assert any("owner not resolved" in w for w in report.warnings)
    assert "triage" not in report.pushed and "criteria" not in report.pushed
    fixed = FakeCloud()
    again = push(fixed, SyncReport())                        # nothing was marked as pushed
    assert again.pushed["criteria"] == 1 and "triage" in again.pushed


def test_the_owner_defaults_to_the_first_viewer(search, settings):
    settings.WATCHER = {**settings.WATCHER, "OWNER_EMAIL": "", "VIEWER_EMAILS": ["owner@example.com"]}
    cloud = FakeCloud()
    push(cloud, SyncReport())
    assert cloud.tables["search_criteria"][search.id]["user_id"] == OWNER


# --- everyone else's searches live only in the cloud (Issue #158) ----------------------------------------

def test_other_peoples_enabled_searches_are_read_grouped_by_person(search):
    cloud = FakeCloud()
    cloud.tables["search_criteria"][search.id] = _web_row(search.id)                       # the owner's: not included
    cloud.tables["search_criteria"][-1] = _web_row(-1, user_id=OTHER, name="Ana 1", neighborhoods=["Belgrano"])
    cloud.tables["search_criteria"][-2] = _web_row(-2, user_id=OTHER, name="Ana off", enabled=False)
    cloud.tables["search_criteria"][-3] = _web_row(-3, user_id="00000000-0000-0000-0000-0000000000c3", name="Beto")
    found = other_users_searches(cloud)
    assert sorted(found) == [OTHER, "00000000-0000-0000-0000-0000000000c3"]
    [ana] = found[OTHER]
    assert (ana.name, ana.neighborhoods, ana.cloud_id) == ("Ana 1", ["Belgrano"], -1)
    assert ana.pk is None                                           # never saved into the owner's local table
    assert SearchCriteria.objects.filter(name="Ana 1").count() == 0


def test_a_broken_row_is_skipped_with_a_warning_and_the_rest_still_load(search):
    cloud = FakeCloud()
    cloud.tables["search_criteria"][-1] = _web_row(-1, user_id=OTHER, name="fine")
    cloud.tables["search_criteria"][-2] = _web_row(-2, user_id=OTHER, name="broken", price_min="not a number")
    report = SyncReport()
    found = other_users_searches(cloud, report)
    assert [c.name for c in found[OTHER]] == ["fine"]
    assert any("search -2" in w for w in report.warnings)


def test_a_person_over_the_cap_is_trimmed_not_crashed(search):
    cloud = FakeCloud()
    for i in range(1, MAX_SEARCHES_PER_USER + 4):
        cloud.tables["search_criteria"][-i] = _web_row(-i, user_id=OTHER, name=f"s{i}")
    report = SyncReport()
    found = other_users_searches(cloud, report)
    assert len(found[OTHER]) == MAX_SEARCHES_PER_USER
    assert len([w for w in report.warnings if "ignored (over" in w]) == 3


def test_soft_deleted_searches_of_others_are_purged_and_the_owners_untouched(search):
    cloud = FakeCloud()
    cloud.tables["search_criteria"][-1] = _web_row(-1, user_id=OTHER, deleted=True)
    cloud.tables["search_criteria"][-2] = _web_row(-2, user_id=OTHER)
    cloud.tables["search_criteria"][search.id] = _web_row(search.id, deleted=True)         # the owner's: pull_criteria's job
    assert [c.cloud_id for c in other_users_searches(cloud)[OTHER]] == [-2]
    assert -1 not in cloud.tables["search_criteria"] and search.id in cloud.tables["search_criteria"]


def test_without_a_resolved_owner_nothing_is_guessed(search):
    report = SyncReport()
    assert other_users_searches(FakeCloud(owner=None), report) == {}
    assert any("owner not resolved" in w for w in report.warnings)

