from datetime import timedelta
from io import StringIO

import httpx
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from watcher.fetch.fetcher import Fetcher
from watcher.models import RosterCandidate, Site
from watcher.services import roster_queue, roster_sweep, roster_triage

from .conftest import fixture

pytestmark = pytest.mark.django_db
BASE = "https://loboinmobiliaria.com"
CATALOG = BASE + "/propiedades.html"


def _fake(monkeypatch, robots):
    calls = []

    def answer(request):
        calls.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        return httpx.Response(200, text=fixture("mandia_sale_p1.html"))

    def build(max_retries):
        return Fetcher("test", delay_seconds=0, max_retries=max_retries, transport=httpx.MockTransport(answer))

    monkeypatch.setattr("watcher.management.commands.review_candidate.build_fetcher", build)
    return calls


def test_catalog_sample_is_pending_and_rate_limited(monkeypatch):
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now)
    calls = _fake(monkeypatch, "User-agent: *\nAllow: /")
    call_command("review_candidate", BASE + "/", stdout=StringIO())
    candidate = RosterCandidate.objects.get(url=BASE)
    assert calls == [BASE + "/robots.txt", CATALOG]
    assert candidate.listing_count == 9 and candidate.complete is False
    assert candidate.status == "needs_review" and not Site.objects.exists()
    now += timedelta(seconds=3599)
    with pytest.raises(CommandError, match="last hour"):
        call_command("review_candidate", "www.loboinmobiliaria.com")
    assert len(calls) == 2
    now += timedelta(seconds=1)
    assert roster_sweep.queue({BASE, "https://www.loboinmobiliaria.com/"}) == []
    assert not roster_triage.approve_candidate(candidate)[0]
    call_command("review_candidate", BASE)
    assert len(calls) == 4 and not Site.objects.exists()


def test_robots_denial_prevents_catalog_and_decisions_survive(monkeypatch):
    calls = _fake(monkeypatch, "User-agent: *\nDisallow: /propiedades.html")
    call_command("review_candidate", BASE)
    candidate = RosterCandidate.objects.get(url=BASE)
    assert candidate.listing_count is None and "Robots" in candidate.reason
    with pytest.raises(CommandError, match="last hour"):
        call_command("review_candidate", BASE)
    candidate.status = "rejected"
    candidate.save()
    with pytest.raises(CommandError, match="decision"):
        call_command("review_candidate", BASE)
    assert calls == [BASE + "/robots.txt"] and not Site.objects.exists()


def test_lobo_registration_and_bulk_exclusion(tmp_path, monkeypatch):
    entry = roster_queue.review_entries()[BASE]
    assert entry["listing_url"] == CATALOG and entry["landing_url"] == BASE + "/"
    assert entry["agency_owned"] and entry["example_detail_url"] is None
    assert entry["crawl_frequency"] == "hourly or less"
    assert roster_sweep.queue({BASE, "https://www.loboinmobiliaria.com/"}) == []
    path = tmp_path / "batch.yaml"
    path.write_text(f"- url: {BASE}\n")
    output = StringIO()
    monkeypatch.setattr(Fetcher, "get", lambda *args, **kwargs: pytest.fail("unexpected request"))
    call_command("add_sites_batch", config=str(path), auto_approve=True, stdout=output)
    assert "Review only" in output.getvalue()
    assert roster_triage.sync_roster(urls=[BASE])["processed"] == 0
    assert not Site.objects.exists()
