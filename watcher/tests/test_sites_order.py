"""Sites ordering, action context and query budget (issue #298)."""
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from selectolax.lexbor import LexborHTMLParser

from watcher.models import Listing, ListingStatus, Site, SiteHealth
from watcher.services import sites_order
from watcher.services.manual_run import RunResult

pytestmark = pytest.mark.django_db


@pytest.fixture
def sites():
    Site.objects.all().delete()
    a = Site.objects.create(name="alpha", base_url="https://a.test", platform="xintel", enabled=False)
    b = Site.objects.create(name="Bravo", base_url="https://b.test", platform="pixel", enabled=True)
    c = Site.objects.create(name="Charlie", base_url="https://c.test", platform="tokko", enabled=True)
    # Formatted d/m order would incorrectly put January before December.
    early = datetime(2025, 12, 31, 23, 59, tzinfo=UTC)
    late = datetime(2026, 1, 1, 0, 1, tzinfo=UTC)
    SiteHealth.objects.create(site=a, paused=False, last_run_at=early, last_success_at=late)
    SiteHealth.objects.create(site=b, paused=True, last_run_at=late, last_success_at=early)
    for site, count in ((a, 2), (b, 10), (c, 100)):
        Listing.objects.bulk_create([
            Listing(site=site, publication_id=f"{status}-{i}", status=status)
            for status in ListingStatus.values for i in range(count)
        ])
    return a, b, c


@pytest.mark.parametrize("column,ascending,descending", [
    ("site", [0, 1, 2], [2, 1, 0]),
    ("platform", [1, 2, 0], [0, 2, 1]),
    ("enabled", [0, 1, 2], [1, 2, 0]),
    ("paused", [0, 1, 2], [1, 0, 2]),
    ("last_run", [0, 1, 2], [1, 0, 2]),
    ("last_success", [1, 0, 2], [0, 1, 2]),
    ("active", [0, 1, 2], [2, 1, 0]),
    ("reserved", [0, 1, 2], [2, 1, 0]),
    ("delisted", [0, 1, 2], [2, 1, 0]),
])
@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_all_columns_order_native_values(admin_client, sites, column, ascending, descending, direction):
    response = admin_client.get("/sites/", {"sort": column, "dir": direction})
    expected = ascending if direction == "asc" else descending
    assert [row["site"].pk for row in response.context["rows"]] == [sites[i].pk for i in expected]
    assert response.context["sort"] == column
    assert response.context["dir"] == direction


def test_null_dates_and_missing_health_are_last_in_both_directions(admin_client, sites):
    SiteHealth.objects.create(site=sites[2])  # health exists, but neither date is published
    d = Site.objects.create(name="Delta", base_url="https://d.test")  # health absent
    for direction in ("asc", "desc"):
        response = admin_client.get("/sites/", {"sort": "last_run", "dir": direction})
        assert [row["site"].pk for row in response.context["rows"]][-2:] == [sites[2].pk, d.pk]


def test_equal_values_have_stable_name_then_id_ties():
    bravo = Site.objects.create(name="Bravo", base_url="https://b.test")
    alpha = Site.objects.create(name="alpha", base_url="https://a.test")
    same_name = Site.objects.create(name="alpha", base_url="https://a2.test")
    for direction in ("asc", "desc"):
        ordered = sites_order.rows("active", direction)
        assert [r["site"].pk for r in ordered] == [alpha.pk, same_name.pk, bravo.pk]
        assert all(r["active"] == r["reserved"] == r["delisted"] == 0 for r in ordered)


@pytest.mark.parametrize("params", [
    {"sort": "https://evil.test"}, {"sort": "name;DROP TABLE"},
    {"sort": "last_run", "dir": "sideways"}, {"dir": "//evil.test"},
])
def test_invalid_parameters_use_safe_default(admin_client, sites, params):
    response = admin_client.get("/sites/", params)
    assert response.context["sort"] == "site"
    assert response.context["dir"] == "asc"
    assert response.status_code == 200


def test_headers_mobile_controls_and_action_context(admin_client, sites):
    response = admin_client.get("/sites/?sort=active&dir=desc")
    dom = LexborHTMLParser(response.content)
    headers = dom.css("table thead th[aria-sort]")
    assert len(headers) == 9
    assert len(dom.css('th[aria-sort="descending"]')) == 1
    current = dom.css_first('th[aria-sort="descending"] a')
    assert current.attributes["href"] == "/sites/?sort=active&dir=asc"
    assert "Sort by Active, ascending" == current.attributes["title"]
    for control_id in ("sites-sort", "sites-direction"):
        assert dom.css_first(f'label[for="{control_id}"]') is not None
    assert len(dom.css("select#sites-sort option")) == 9
    assert dom.css_first('select#sites-direction option[selected]').attributes["value"] == "desc"
    for form in dom.css('form[method="post"]'):
        if form.attributes.get("action") == "/sites/sync/":
            continue
        assert form.css_first('input[name="sort"]').attributes["value"] == "active"
        assert form.css_first('input[name="dir"]').attributes["value"] == "desc"
    # The mobile GET form performs ordering without depending on JavaScript.
    assert dom.css_first('form[aria-label="Sort sites"]').attributes["method"] == "get"


def test_order_is_remembered_on_return(admin_client, sites):
    admin_client.get("/sites/?sort=reserved&dir=desc")
    response = admin_client.get("/sites/")
    assert response.context["sort"] == "reserved"
    assert response.context["dir"] == "desc"


def test_toggle_preserves_order_and_only_changes_target(admin_client, sites):
    a, b, _ = sites
    response = admin_client.post("/sites/", {"site_id": a.pk, "sort": "last_success", "dir": "desc"})
    assert response.url == "/sites/?sort=last_success&dir=desc"
    a.refresh_from_db()
    b.refresh_from_db()
    assert a.enabled and b.enabled


@pytest.mark.parametrize("all_sites", [False, True])
def test_run_preserves_order_and_correct_target(admin_client, sites, all_sites):
    payload = {"sort": "active", "dir": "asc", "next": "https://evil.test"}
    if not all_sites:
        payload["site_id"] = sites[1].pk
    with patch("watcher.views.run_now", return_value=RunResult(ok=True, message="queued")) as run:
        response = admin_client.post("/sites/run/", payload)
    assert response.url == "/sites/?sort=active&dir=asc"
    run.assert_called_once_with(site_name=None if all_sites else sites[1].name)


def test_sorted_counts_use_one_query_even_with_many_sites(django_assert_num_queries, sites):
    # The listing counts plus one query for every site's run history (Issue #225): constant, not per site.
    with django_assert_num_queries(2):
        rows = sites_order.rows("active", "desc")
        assert [r["active"] for r in rows] == [100, 10, 2]
        assert [r["reserved"] for r in rows] == [100, 10, 2]
        assert [r["delisted"] for r in rows] == [100, 10, 2]
        assert [r["health"].paused if r["health"] else None for r in rows] == [None, True, False]
