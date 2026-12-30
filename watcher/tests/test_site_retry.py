"""A site paused by a parse anomaly is retried on its own after a cool-down (Issue #148)."""
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from watcher.management.commands import run_watch as rw
from watcher.models import Platform, Site, SiteHealth, SiteRun
from watcher.services.ingest import RunReport
from watcher.services.site_quality import PROBATION_RUNS
from watcher.services.site_retry import RETRY_AFTER, due_for_retry

pytestmark = pytest.mark.django_db


class _FakeFetcher:
    def close(self):
        pass


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(rw, "build_fetcher", _FakeFetcher)


def _paused(name="Rcm", *, anomaly=True, ago=timedelta(hours=7), probation=0):
    site = Site.objects.create(name=name, base_url=f"https://{name}", platform=Platform.TOKKO)
    SiteHealth.objects.create(site=site, paused=True, parse_anomaly=anomaly, note="no cards parsed",
                              last_run_at=timezone.now() - ago, probation_runs_left=probation)
    return site


def _run(monkeypatch, ingest):
    monkeypatch.setattr(rw, "ingest_site", ingest)
    call_command("run_watch", "--no-fx", "--no-alerts", "--no-repair")


def _ok(site, **_):
    return RunReport(site=site, pages_fetched=5, seen=60, complete=True)


def test_due_for_retry_rules():
    now = timezone.now()
    assert due_for_retry(SiteHealth(paused=True, parse_anomaly=True, last_run_at=now - RETRY_AFTER - timedelta(minutes=1)))
    assert due_for_retry(SiteHealth(paused=True, parse_anomaly=True, last_run_at=None))
    health = SiteHealth(paused=True, parse_anomaly=True, last_run_at=now)
    assert not due_for_retry(health, now + timedelta(seconds=3599))
    assert due_for_retry(health, now + timedelta(hours=1))
    assert not due_for_retry(SiteHealth(paused=True, parse_anomaly=False, last_run_at=None))   # paused by hand
    assert not due_for_retry(SiteHealth(paused=False, parse_anomaly=True, last_run_at=None))
    assert not due_for_retry(None)


def test_a_paused_site_that_now_works_resumes_on_probation(monkeypatch):
    site = _paused()
    seen = []
    _run(monkeypatch, lambda s, **kw: seen.append(s) or _ok(s))
    assert seen == [site]
    health = SiteHealth.objects.get(site=site)
    assert health.paused is False and health.probation_runs_left == PROBATION_RUNS
    assert SiteRun.objects.get().outcome != SiteRun.Outcome.SKIPPED


def test_a_retry_that_hits_the_anomaly_again_stays_paused_without_new_probation(monkeypatch):
    site = _paused(probation=0)

    def still_broken(s, **_):
        SiteHealth.objects.filter(site=s).update(paused=True, parse_anomaly=True, note="still no cards")
        return RunReport(site=s, anomaly=True, note="still no cards")

    _run(monkeypatch, still_broken)
    health = SiteHealth.objects.get(site=site)
    assert health.paused is True and health.probation_runs_left == 0   # no fresh probation for a bad site


def test_a_timed_out_retry_restores_the_previous_paused_state(monkeypatch):
    site = _paused()
    _run(monkeypatch, lambda s, **_: RunReport(site=s, timed_out=True, complete=False))
    health = SiteHealth.objects.get(site=site)
    assert health.paused is True and health.parse_anomaly is True
    assert health.probation_runs_left == 0
    assert health.note == "no cards parsed"


def test_a_retry_that_crashes_puts_the_site_back_and_waits_before_trying_again(monkeypatch):
    site = _paused()

    def dns_down(s, **_):
        raise RuntimeError("getaddrinfo failed")

    _run(monkeypatch, dns_down)
    health = SiteHealth.objects.get(site=site)
    assert health.paused is True and health.parse_anomaly is True
    assert "getaddrinfo failed" in health.note
    assert not due_for_retry(health)               # attempted just now: the next retry is 6 h away


def test_recent_and_hand_paused_sites_are_skipped(monkeypatch):
    recent = _paused("Recent", ago=timedelta(seconds=3599))
    manual = _paused("Manual", anomaly=False, ago=timedelta(days=30))
    seen = []
    _run(monkeypatch, lambda s, **kw: seen.append(s) or _ok(s))
    assert seen == []
    assert SiteHealth.objects.get(site=recent).paused and SiteHealth.objects.get(site=manual).paused
    assert set(SiteRun.objects.values_list("outcome", flat=True)) == {SiteRun.Outcome.SKIPPED}


def test_probation_count_of_a_site_already_on_probation_is_kept_when_larger(monkeypatch):
    site = _paused(probation=PROBATION_RUNS + 2)
    _run(monkeypatch, _ok)
    assert SiteHealth.objects.get(site=site).probation_runs_left == PROBATION_RUNS + 2
