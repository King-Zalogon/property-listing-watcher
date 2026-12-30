from datetime import timedelta

import httpx
import pytest
from django.core.management import call_command
from django.utils import timezone

from watcher.fetch.fetcher import Fetcher
from watcher.models import Listing, ListingStatus, RosterCandidate, Site
from watcher.platforms.lobo import BASE, NAME
from watcher.services.lobo import register_approved_lobo
from watcher.services.site_quality import PROBATION_RUNS

from .conftest import fixture

pytestmark = pytest.mark.django_db


def _watch(monkeypatch, script, site=None):
    paths = []

    def answer(request):
        path = request.url.path
        paths.append(path)
        return httpx.Response(200, text={
            "/robots.txt": "User-agent: *\nAllow: /",
            "/propiedades.html": '<script src="/js/propiedades.php"></script>',
            "/js/propiedades.php": script,
        }[path])

    def build():
        return Fetcher("test", delay_seconds=0, max_retries=1, transport=httpx.MockTransport(answer))

    monkeypatch.setattr("watcher.management.commands.run_watch.build_fetcher", build)
    call_command("run_watch", site=site, no_fx=True, no_alerts=True, no_repair=True)
    return paths


def test_owner_approved_candidate_enters_regular_watch(monkeypatch):
    candidate = RosterCandidate.objects.create(url=BASE, status="needs_review", checked_at=timezone.now())
    data = fixture("lobo_catalog.txt")
    assert _watch(monkeypatch, data) == []
    candidate.checked_at -= timedelta(hours=1)
    candidate.save()
    assert _watch(monkeypatch, data) == ["/robots.txt", "/propiedades.html", "/js/propiedades.php"]
    candidate.refresh_from_db()
    assert candidate.status == "approved" and candidate.site.enabled
    assert candidate.site.health.probation_runs_left == PROBATION_RUNS - 1
    assert Listing.objects.filter(status=ListingStatus.ACTIVE).count() == 7
    assert Listing.objects.get(publication_id="LOB-004").status == ListingStatus.RESERVED
    assert Listing.objects.get(publication_id="LOB-008").status == ListingStatus.DELISTED
    assert _watch(monkeypatch, data) == []
    assert Site.objects.count() == 1


def test_explicit_first_run_and_broken_catalog(monkeypatch):
    data = fixture("lobo_catalog.txt")
    _watch(monkeypatch, data, NAME)
    site = Site.objects.get()
    assert site.health.last_success_at
    site.health.last_run_at -= timedelta(hours=2)
    site.health.save()
    _watch(monkeypatch, "const PROPIEDADES = [];")
    site.refresh_from_db()
    assert site.health.paused and Listing.objects.filter(status=ListingStatus.ACTIVE).count() == 7


def test_preserve_owner_decisions():
    register_approved_lobo(None)
    assert not Site.objects.exists()
    candidate = RosterCandidate.objects.create(url=BASE, status="rejected")
    register_approved_lobo(NAME)
    assert not Site.objects.exists()
    candidate.status = "needs_review"
    candidate.save()
    register_approved_lobo("Elsewhere")
    assert not Site.objects.exists()
    Site.objects.create(base_url=BASE, name=NAME, enabled=False)
    register_approved_lobo(NAME)
    assert not Site.objects.get().enabled


def test_unreachable_robots_still_reserves_interval(monkeypatch):
    def unavailable(request):
        return httpx.Response(503)

    def build():
        return Fetcher("test", delay_seconds=0, max_retries=1, transport=httpx.MockTransport(unavailable))

    monkeypatch.setattr("watcher.management.commands.run_watch.build_fetcher", build)
    call_command("run_watch", site=NAME, no_fx=True, no_alerts=True, no_repair=True)
    assert Site.objects.get().health.last_run_at
    assert _watch(monkeypatch, fixture("lobo_catalog.txt")) == []
    assert not Listing.objects.exists()
