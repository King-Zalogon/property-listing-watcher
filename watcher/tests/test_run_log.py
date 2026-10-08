"""Run history: run_watch records a WatchRun + SiteRuns; freshness/prune helpers."""
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from watcher.management.commands import run_watch as rw
from watcher.models import Platform, Site, SiteHealth, SiteRun, WatchRun
from watcher.services.ingest import RunReport
from watcher.services.run_log import finish_run, freshness, prune_runs, start_run, summarize

pytestmark = pytest.mark.django_db


class _FakeFetcher:
    def close(self):
        pass


@pytest.fixture
def no_network(monkeypatch):
    monkeypatch.setattr(rw, "build_fetcher", _FakeFetcher)


def _report(site, *, complete=True, seen=5, anomaly=False, new=0):
    r = RunReport(site=site, pages_fetched=1, seen=seen, complete=complete, anomaly=anomaly)
    r.new_listings = [object()] * new
    return r


def test_run_watch_records_each_site_outcome(no_network, monkeypatch):
    ok = Site.objects.create(name="Ok", base_url="https://a", platform=Platform.TOKKO)
    part = Site.objects.create(name="Part", base_url="https://b", platform=Platform.TOKKO)
    boom = Site.objects.create(name="Boom", base_url="https://c", platform=Platform.TOKKO)
    paused = Site.objects.create(name="Paused", base_url="https://d", platform=Platform.TOKKO)
    SiteHealth.objects.create(site=paused, paused=True)

    def fake_ingest(site, fx=None, fetcher=None, client=None):
        if site == boom:
            raise RuntimeError("network down")
        return _report(site, complete=site != part, new=2 if site == ok else 0)

    monkeypatch.setattr(rw, "ingest_site", fake_ingest)
    call_command("run_watch", "--no-fx", "--no-alerts", "--trigger", "scheduled")

    run = WatchRun.objects.get()
    assert run.trigger == WatchRun.Trigger.SCHEDULED
    assert run.status == WatchRun.Status.PARTIAL
    assert run.finished_at is not None
    outcomes = {sr.site_name: sr.outcome for sr in run.site_runs.all()}
    assert outcomes == {
        "Ok": SiteRun.Outcome.OK,
        "Part": SiteRun.Outcome.INCOMPLETE,
        "Boom": SiteRun.Outcome.FAILED,
        "Paused": SiteRun.Outcome.SKIPPED,
    }
    assert run.site_runs.get(site_name="Ok").new_count == 2
    assert "network down" in run.site_runs.get(site_name="Boom").error


def test_run_watch_all_ok_is_ok(no_network, monkeypatch):
    Site.objects.create(name="Ok", base_url="https://a", platform=Platform.TOKKO)
    monkeypatch.setattr(rw, "ingest_site", lambda site, **kw: _report(site))
    call_command("run_watch", "--no-fx", "--no-alerts")
    run = WatchRun.objects.get()
    assert run.status == WatchRun.Status.OK
    assert run.trigger == WatchRun.Trigger.CLI


def test_run_watch_records_timeout_diagnostics(no_network, monkeypatch):
    site = Site.objects.create(name="Slow", base_url="https://slow", platform=Platform.TOKKO)
    monkeypatch.setattr(rw, "ingest_site", lambda s, **kw: RunReport(
        site=s, timed_out=True, complete=False, note="budget reached; delisting skipped",
        duration_seconds=900.0, pages_fetched=12, requests_attempted=15,
        retry_count=3, last_progress="request 12 completed",
    ))
    call_command("run_watch", "--no-fx", "--no-alerts")
    run = WatchRun.objects.get()
    site_run = run.site_runs.get(site=site)
    assert site_run.outcome == SiteRun.Outcome.TIMED_OUT
    assert (site_run.duration_seconds, site_run.pages_fetched, site_run.requests_attempted,
            site_run.retry_count, site_run.last_progress) == (
                900.0, 12, 15, 3, "request 12 completed")
    assert "timed out" in summarize(run)


def test_run_watch_persists_quality_verdict_and_metrics(no_network, monkeypatch):
    site = Site.objects.create(name="Measured", base_url="https://measured", platform=Platform.TOKKO)
    monkeypatch.setattr(rw, "ingest_site", lambda s, **kw: RunReport(
        site=s, complete=True, seen=1, quality_verdict="suspect",
        quality_metrics={"http_error_rate": 0.5, "duration_seconds": 40},
    ))

    call_command("run_watch", "--no-fx", "--no-alerts")

    site_run = SiteRun.objects.get(site=site)
    assert site_run.quality_verdict == "suspect"
    assert site_run.quality_metrics == {"http_error_rate": 0.5, "duration_seconds": 40}


def test_run_watch_prints_optional_attribute_coverage(monkeypatch):
    site = Site.objects.create(name="Hakim", base_url="https://a", platform=Platform.TOKKO)
    report = RunReport(
        site=site, pages_fetched=1, seen=2, complete=True,
        attribute_coverage={
            "expensas_ars": {"present": 1, "total": 2, "percent": 50.0},
            "balcony": {"present": 0, "total": 2, "percent": 0.0},
        },
    )
    monkeypatch.setattr(rw, "ingest_site", lambda *args, **kwargs: report)
    output = StringIO()

    rw.Command(stdout=output)._run_one(site, fx=None, fetcher=None)

    assert "[Hakim] pages=1 seen=2" in output.getvalue()
    assert "attribute coverage: expensas_ars=1/2 (50%); balcony=0/2 (0%)" in output.getvalue()


def test_run_watch_crash_marks_run_failed(no_network, monkeypatch):
    Site.objects.create(name="Ok", base_url="https://a", platform=Platform.TOKKO)
    monkeypatch.setattr(rw, "ingest_site", lambda site, **kw: _report(site))

    def dedup_crash():
        raise ValueError("dedup exploded")

    monkeypatch.setattr(rw, "find_duplicate_candidates", dedup_crash)
    with pytest.raises(ValueError):
        call_command("run_watch", "--no-fx", "--no-alerts")
    run = WatchRun.objects.get()
    assert run.status == WatchRun.Status.FAILED
    assert "dedup exploded" in run.error


def test_summarize_describes_each_site():
    site = Site.objects.create(name="Hakim", base_url="https://a", platform=Platform.TOKKO)
    run = start_run()
    SiteRun.objects.create(run=run, site=site, site_name="Hakim", outcome=SiteRun.Outcome.OK,
                           seen=70, new_count=1, price_changes=2)
    SiteRun.objects.create(run=run, site_name="Gone", outcome=SiteRun.Outcome.SKIPPED)
    finish_run(run)
    msg = summarize(run)
    assert "Hakim: 70 listings checked, 1 new, 2 price changes" in msg
    assert "Gone: skipped (already paused)" in msg


def test_freshness_none_before_any_run():
    assert freshness() is None


def test_freshness_stale_when_last_good_run_is_old(settings):
    settings.WATCHER = {**settings.WATCHER, "STALE_HOURS": 24}
    now = timezone.now()
    old = start_run()
    finish_run(old)
    WatchRun.objects.filter(pk=old.pk).update(started_at=now - timedelta(hours=30),
                                              finished_at=now - timedelta(hours=30))
    failed = start_run()
    finish_run(failed, error="boom")  # a recent failure doesn't make it fresh

    f = freshness(now=now)
    assert f["stale"] is True
    assert f["last"].pk == failed.pk
    assert f["last_good"].pk == old.pk


def test_freshness_fresh_after_recent_ok_run():
    finish_run(start_run())
    assert freshness()["stale"] is False


def test_prune_runs_keeps_recent_and_newest():
    now = timezone.now()
    for days in (400, 300, 10):
        r = finish_run(start_run())
        WatchRun.objects.filter(pk=r.pk).update(started_at=now - timedelta(days=days))
    assert prune_runs(180, now=now) == 2
    assert WatchRun.objects.count() == 1
    # The newest run survives even when everything is older than the window.
    assert prune_runs(1, now=now) == 0


def test_start_run_closes_abandoned_runs():
    now = timezone.now()
    old = start_run()
    WatchRun.objects.filter(pk=old.pk).update(started_at=now - timedelta(hours=3))
    recent = start_run()
    WatchRun.objects.filter(pk=recent.pk).update(started_at=now - timedelta(minutes=10))
    start_run()
    old.refresh_from_db()
    recent.refresh_from_db()
    assert old.status == WatchRun.Status.FAILED and "Interrupted" in old.error
    assert recent.status == WatchRun.Status.RUNNING   # could still be genuinely running
