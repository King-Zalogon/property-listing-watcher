"""Runs page + "last checked" line on Matches/Sites."""
from datetime import timedelta

import pytest
from django.utils import timezone

from watcher.models import Platform, Site, SiteRun, WatchRun
from watcher.services.run_log import finish_run, start_run
from watcher.templatetags.watcher_extras import ago, duration

pytestmark = pytest.mark.django_db


def _run(site_outcomes, *, hours_ago=1, error=""):
    run = start_run(trigger=WatchRun.Trigger.SCHEDULED)
    for name, outcome in site_outcomes:
        site, _ = Site.objects.get_or_create(name=name, base_url=f"https://{name}",
                                             platform=Platform.TOKKO)
        SiteRun.objects.create(run=run, site=site, site_name=name, outcome=outcome,
                               seen=10, new_count=2, price_changes=1)
    finish_run(run, error=error)
    ts = timezone.now() - timedelta(hours=hours_ago)
    WatchRun.objects.filter(pk=run.pk).update(started_at=ts - timedelta(seconds=30), finished_at=ts)
    return run


def test_runs_page_lists_runs_with_totals(admin_client):
    _run([("Hakim", SiteRun.Outcome.OK), ("Elite", SiteRun.Outcome.ANOMALY)])
    body = admin_client.get("/runs/").content.decode()
    assert "Run history" in body
    assert "1/2 OK" in body                          # sites summary
    assert "Parse anomaly (paused)" in body          # per-site detail
    assert 'class="badge badge-run-partial"' in body
    assert "30 s" in body                             # duration


def test_runs_page_newest_first(admin_client):
    _run([("A", SiteRun.Outcome.OK)], hours_ago=30)
    _run([("B", SiteRun.Outcome.OK)], hours_ago=2)
    body = admin_client.get("/runs/").content.decode()
    assert body.index("2 h ago") < body.index("1 day ago")


def test_runs_page_empty_state(admin_client):
    body = admin_client.get("/runs/").content.decode()
    assert "No runs recorded yet" in body


def test_runs_page_requires_login(client):
    assert client.get("/runs/").status_code == 302


def test_matches_shows_last_checked(admin_client):
    _run([("Hakim", SiteRun.Outcome.OK)], hours_ago=3)
    body = admin_client.get("/").content.decode()
    assert "Last checked" in body
    assert "3 h ago" in body


def test_matches_warns_when_stale(admin_client, settings):
    settings.WATCHER = {**settings.WATCHER, "STALE_HOURS": 24}
    _run([("Hakim", SiteRun.Outcome.OK)], hours_ago=30)
    body = admin_client.get("/").content.decode()
    assert "No successful check in over 24 h" in body


def test_sites_shows_no_runs_yet(admin_client):
    body = admin_client.get("/sites/").content.decode()
    assert "No crawl has been recorded yet" in body


@pytest.mark.parametrize("delta, label", [
    (timedelta(seconds=10), "just now"),
    (timedelta(minutes=5), "5 min ago"),
    (timedelta(hours=3), "3 h ago"),
    (timedelta(hours=1, minutes=58), "2 h ago"),
    (timedelta(hours=23, minutes=45), "1 day ago"),
    (timedelta(days=1, hours=2), "1 day ago"),
    (timedelta(days=4), "4 days ago"),
])
def test_ago(delta, label):
    now = timezone.now()
    assert ago(now - delta, now) == label


def test_duration():
    assert duration(timedelta(seconds=42)) == "42 s"
    assert duration(timedelta(seconds=185)) == "3 min 5 s"
    assert duration(None) == "—"
