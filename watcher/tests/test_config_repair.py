"""A site paused by a parse anomaly gets a replacement config proposed
(services/config_repair); the user applies or dismisses it."""
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from watcher.management.commands import run_watch as rw
from watcher.models import (
    ConfigProposal,
    Listing,
    ListingStatus,
    Operation,
    Platform,
    Site,
    SiteConfig,
    SiteHealth,
)
from watcher.onboarding import synth
from watcher.services import config_repair
from watcher.services.ingest import build_adapter

from .conftest import FakeResponse, fixture

pytestmark = pytest.mark.django_db
BASE = "https://nueva.com.ar"


class _Fetcher:
    user_agent = "PropertyWatcher-test"

    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, headers=None, check_robots=True):
        self.calls.append(url)
        body = self.pages.get(url.rstrip("/"))
        return FakeResponse(body) if body is not None else FakeResponse("", status_code=404)

    def close(self):
        pass


def _live_ids():
    spec, score = synth.synthesize(fixture("mandia_sale_p1.html"), base_url=BASE)
    return [pl.publication_id for pl in score.listings]


def _paused_site(known_ids=(), platform=Platform.TOKKO):
    site = Site.objects.create(name="Nueva", base_url=BASE, platform=platform)
    SiteHealth.objects.create(site=site, paused=True, parse_anomaly=True, note="0 cards parsed")
    for pid in known_ids:
        Listing.objects.create(site=site, publication_id=pid, canonical_url=f"{BASE}/p/{pid}",
                               operation_type=Operation.SALE, first_seen=timezone.now())
    return site


@pytest.fixture
def live():
    return _Fetcher({BASE: fixture("mandia_sale_p1.html")})


def test_proposal_keeps_the_known_listings(live):
    site = _paused_site(_live_ids()[:6])
    proposal, msg = config_repair.propose_repair(site, live)
    assert proposal is not None, msg
    assert (proposal.listings, proposal.with_price, proposal.known, proposal.found_again) == (9, 8, 6, 6)
    assert proposal.status == ConfigProposal.Status.PENDING
    assert SiteHealth.objects.get(site=site).paused          # nothing applied yet


def test_no_proposal_when_listing_ids_would_change(live):
    site = _paused_site(["111", "222", "333"])
    proposal, msg = config_repair.propose_repair(site, live)
    assert proposal is None and "only 0 of the 3" in msg
    assert SiteHealth.objects.get(site=site).repair_checked_at is not None


def test_no_proposal_for_a_page_without_listings():
    site = _paused_site()
    proposal, msg = config_repair.propose_repair(site, _Fetcher({BASE: "<html><p>Contacto</p></html>"}))
    assert proposal is None and "no listing cards" in msg


def test_apply_switches_to_the_config_and_resumes(live):
    site = _paused_site(_live_ids())
    proposal, _ = config_repair.propose_repair(site, live)
    config_repair.apply_proposal(proposal)
    site.refresh_from_db()
    health = SiteHealth.objects.get(site=site)
    assert site.platform == Platform.OTHER and not health.paused and not health.parse_anomaly
    assert site.config.selector_origin == SiteConfig.Origin.INDUCED
    assert "replaced the tokko adapter" in site.config.notes
    assert type(build_adapter(site, None)).__name__ == "GenericConfigAdapter"
    assert Listing.objects.filter(site=site, status=ListingStatus.ACTIVE).count() == 9


def test_when_repair_is_attempted():
    site = _paused_site()
    now = timezone.now()
    assert config_repair.needs_repair(site, now)
    SiteHealth.objects.filter(site=site).update(repair_checked_at=now - timedelta(days=1))
    assert not config_repair.needs_repair(site, now)                     # tried recently
    SiteHealth.objects.filter(site=site).update(repair_checked_at=now - timedelta(days=4))
    assert config_repair.needs_repair(site, now)
    p = ConfigProposal.objects.create(site=site, spec={}, listings=1, with_price=1, known=0, found_again=0)
    assert not config_repair.needs_repair(site, now)                     # one is waiting
    config_repair.dismiss_proposal(p)
    assert not config_repair.needs_repair(site, now)                     # just dismissed
    SiteHealth.objects.filter(site=site).update(paused=False)
    ConfigProposal.objects.all().delete()
    assert not config_repair.needs_repair(site, now)                     # healthy


def test_run_watch_proposes_with_the_shared_fetcher(live, monkeypatch):
    site = _paused_site(_live_ids())
    monkeypatch.setattr(rw, "build_fetcher", lambda: live)
    call_command("run_watch", "--no-fx", "--no-alerts")
    assert site.config_proposals.count() == 1
    call_command("run_watch", "--no-fx", "--no-alerts")                 # already pending: no refetch
    assert site.config_proposals.count() == 1
    assert live.calls.count(BASE) == 1


def test_a_failing_repair_never_fails_the_run(monkeypatch):
    _paused_site()

    class Broken:
        def get(self, *a, **k):
            raise ConnectionError("offline")

        def close(self):
            pass

    monkeypatch.setattr(rw, "build_fetcher", Broken)
    call_command("run_watch", "--no-fx", "--no-alerts")                 # no exception


def test_banner_offers_apply_and_dismiss(client, django_user_model, live):
    django_user_model.objects.create_user("u", password="p")
    client.login(username="u", password="p")
    site = _paused_site(_live_ids())
    proposal, _ = config_repair.propose_repair(site, live)
    body = client.get("/").content
    assert b"A replacement scraper config was generated" in body and b"Apply and resume" in body
    resp = client.post("/sites/repair/", {"proposal_id": proposal.pk, "action": "apply"})
    assert resp.status_code == 302
    assert not SiteHealth.objects.get(site=site).paused
    assert b"is <span" not in client.get("/").content                  # banner gone
    # A decided proposal can't be applied twice.
    assert client.post("/sites/repair/", {"proposal_id": proposal.pk, "action": "apply"}).status_code == 404
