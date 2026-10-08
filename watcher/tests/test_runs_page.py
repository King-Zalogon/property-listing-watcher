"""Runs page + "last checked" line on Matches/Sites."""
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from watcher.management.commands import run_watch
from watcher.models import Platform, Site, SiteRun, WatchRun
from watcher.services.ingest import RunReport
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


def test_runs_page_uses_configured_total_for_active_run(admin_client):
    run = WatchRun.objects.create(
        trigger=WatchRun.Trigger.MANUAL, status=WatchRun.Status.RUNNING, sites_total=3
    )
    site = Site.objects.create(name="Hakim", base_url="https://hakim.example", platform=Platform.TOKKO)
    SiteRun.objects.create(run=run, site=site, site_name=site.name, outcome=SiteRun.Outcome.OK)

    body = admin_client.get("/runs/").content.decode()

    assert "1/3 OK" in body


def test_runs_page_exposes_timeout_diagnostics(admin_client):
    run = start_run(trigger=WatchRun.Trigger.MANUAL)
    SiteRun.objects.create(
        run=run, site_name="Slow Agency", outcome=SiteRun.Outcome.TIMED_OUT,
        pages_fetched=12, requests_attempted=15, retry_count=3,
        duration_seconds=900, last_progress="request 12 completed",
        note="site crawl timed out; delisting skipped",
    )
    finish_run(run)

    body = admin_client.get("/runs/").content.decode()

    assert "Timed out (no delisting)" in body
    assert "12 pages · 15 requests · 3 retries" in body
    assert "900" in body
    assert "request 12 completed" in body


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


def test_run_watch_persists_active_site_progress_and_clears_it(monkeypatch):
    sites = [
        Site.objects.create(name=name, base_url=f"https://{name}.example", platform=Platform.TOKKO)
        for name in ("Hakim", "Mandia")
    ]
    observed = []

    class FakeFetcher:
        def close(self):
            pass

    def fake_ingest(site, *, fx, fetcher):
        run = WatchRun.objects.get(status=WatchRun.Status.RUNNING)
        observed.append((run.current_site, run.current_site_started_at, run.sites_total,
                         run.site_runs.count()))
        return RunReport(site=site, pages_fetched=1, seen=3, complete=True)

    monkeypatch.setattr(run_watch, "build_fetcher", FakeFetcher)
    monkeypatch.setattr(run_watch, "ingest_site", fake_ingest)
    monkeypatch.setattr(run_watch, "find_duplicate_candidates", lambda: [])

    call_command(
        "run_watch", "--no-fx", "--no-repair", "--no-alerts", stdout=StringIO()
    )

    run = WatchRun.objects.get()
    assert [item[0] for item in observed] == [site.name for site in sites]
    assert all(started_at is not None and total == 2 for _, started_at, total, _ in observed)
    assert [done for _, _, _, done in observed] == [0, 1]
    assert run.sites_total == 2
    assert run.current_site == ""
    assert run.current_site_started_at is None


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
