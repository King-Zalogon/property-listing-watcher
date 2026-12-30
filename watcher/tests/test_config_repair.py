"""A site paused by a parse anomaly gets a replacement config proposed
(services/config_repair); the user applies or dismisses it."""
from datetime import timedelta
from io import StringIO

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

    def get(self, url, headers=None, check_robots=True, redirect_guard=None):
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
    SiteHealth.objects.filter(site=site).update(repair_checked_at=now - timedelta(seconds=3599))
    assert not config_repair.needs_repair(site, now)                     # tried recently
    SiteHealth.objects.filter(site=site).update(repair_checked_at=now - timedelta(hours=1))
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


# --- Issue #131: stale sites are repaired too; a safe proposal is applied without a click -----------

MANDIA = "https://mandiapropiedades.com"   # the fixture's own host: a proposal's links must stay on the site


def _stale_site(known_ids=(), platform=Platform.TOKKO, days=3, base=BASE):
    site = Site.objects.create(name="Vieja", base_url=base, platform=platform)
    SiteHealth.objects.create(site=site, last_run_at=timezone.now(), last_success_at=timezone.now() - timedelta(days=days))
    for pid in known_ids:
        Listing.objects.create(site=site, publication_id=pid, canonical_url=f"{base}/p/{pid}",
                               operation_type=Operation.SALE, first_seen=timezone.now())
    return site


@pytest.fixture
def live_on_its_own_host():
    return _Fetcher({MANDIA: fixture("mandia_sale_p1.html")})


def _paused_on_mandia(known_ids=()):
    site = Site.objects.create(name="Nueva", base_url=MANDIA, platform=Platform.TOKKO)
    SiteHealth.objects.create(site=site, paused=True, parse_anomaly=True, note="0 cards parsed")
    for pid in known_ids:
        Listing.objects.create(site=site, publication_id=pid, canonical_url=f"{MANDIA}/p/{pid}",
                               operation_type=Operation.SALE, first_seen=timezone.now())
    return site


def test_a_stale_site_needs_repair_even_though_it_is_not_paused():
    site = _stale_site()
    assert config_repair.needs_repair(site)


def test_a_healthy_a_brand_new_or_disabled_site_is_left_alone():
    assert not config_repair.needs_repair(_stale_site(days=0))               # succeeded just now
    new = Site.objects.create(name="Nueva2", base_url="https://n2.example", platform=Platform.TOKKO)
    SiteHealth.objects.create(site=new)                                     # never ran: not stale
    assert not config_repair.needs_repair(new)
    off = _stale_site()
    Site.objects.filter(pk=off.pk).update(enabled=False)
    off.refresh_from_db()
    assert not config_repair.needs_repair(off)


def _proposal(**kw):
    from watcher.services import site_quality
    p = ConfigProposal(spec={}, listings=9, with_price=9, known=10, found_again=9, complete=True)
    for k, v in kw.items():
        setattr(p, k, v)
    p.quality = site_quality.QualityReport()
    return p


def test_safe_to_auto_apply_rules():
    from watcher.services import site_quality
    assert config_repair.safe_to_auto_apply(_proposal())                                   # 9 of 10, complete, ok
    assert config_repair.safe_to_auto_apply(_proposal(known=0, found_again=0))             # nothing stored to lose
    assert not config_repair.safe_to_auto_apply(_proposal(found_again=7))                  # 70% < 80%
    assert not config_repair.safe_to_auto_apply(_proposal(complete=False))
    bad = _proposal()
    bad.quality = site_quality.QualityReport(failures=["only 20% of listings have a believable price"])
    assert not config_repair.safe_to_auto_apply(bad)
    unchecked = ConfigProposal(spec={}, listings=9, with_price=9, known=0, found_again=0, complete=True)
    assert not config_repair.safe_to_auto_apply(unchecked)                                 # never assessed


def test_run_watch_applies_a_safe_proposal_and_the_site_resumes_on_probation(live_on_its_own_host, monkeypatch):
    site = _paused_on_mandia(_live_ids())
    monkeypatch.setattr(rw, "build_fetcher", lambda: live_on_its_own_host)
    out = StringIO()
    call_command("run_watch", "--no-fx", "--no-alerts", stdout=out)
    site.refresh_from_db()
    health = SiteHealth.objects.get(site=site)
    proposal = site.config_proposals.get()
    assert proposal.status == ConfigProposal.Status.APPLIED and "(automatic)" in out.getvalue()
    assert site.platform == Platform.OTHER and not health.paused
    assert health.probation_runs_left >= 2                  # 3 after applying, one run already counted


def test_a_proposal_that_finds_too_few_known_listings_still_waits_for_the_owner(live_on_its_own_host, monkeypatch):
    site = _paused_on_mandia(_live_ids()[:6] + ["x1", "x2", "x3", "x4"])    # 6 of 10 found again: >= 50%, < 80%
    monkeypatch.setattr(rw, "build_fetcher", lambda: live_on_its_own_host)
    call_command("run_watch", "--no-fx", "--no-alerts")
    proposal = site.config_proposals.get()
    assert proposal.status == ConfigProposal.Status.PENDING
    assert SiteHealth.objects.get(site=site).paused


def test_run_watch_repairs_a_stale_site_that_was_never_paused(live_on_its_own_host, monkeypatch):
    site = _stale_site(_live_ids(), base=MANDIA)
    monkeypatch.setattr(rw, "build_fetcher", lambda: live_on_its_own_host)  # its Tokko /Venta is a 404 here
    call_command("run_watch", "--no-fx", "--no-alerts")
    site.refresh_from_db()
    assert site.config_proposals.get().status == ConfigProposal.Status.APPLIED
    assert site.platform == Platform.OTHER and site.config.selector_origin == SiteConfig.Origin.INDUCED


def test_a_proposal_whose_links_leave_the_site_waits_for_the_owner(live, monkeypatch):
    site = _paused_site(_live_ids())                                         # site is nueva.com.ar, links go to mandia
    monkeypatch.setattr(rw, "build_fetcher", lambda: live)
    call_command("run_watch", "--no-fx", "--no-alerts")
    assert site.config_proposals.get().status == ConfigProposal.Status.PENDING


# --- Issue #250: a flagged AND degraded site is repaired before it breaks, but only on evidence ------------------

def _degraded_site(known_ids=(), price_now=0.3):
    """A site on MANDIA that still runs (not paused, fresh success), whose page structure is flagged and whose price
    coverage fell from 95% to ``price_now`` against its own six-run history."""
    from watcher.models import SiteDrift, SiteRun, WatchRun

    site = Site.objects.create(name="Degradada", base_url=MANDIA, platform=Platform.TOKKO)
    SiteHealth.objects.create(site=site, last_run_at=timezone.now(), last_success_at=timezone.now())
    for pid in known_ids:
        Listing.objects.create(site=site, publication_id=pid, canonical_url=f"{MANDIA}/p/{pid}",
                               operation_type=Operation.SALE, first_seen=timezone.now())
    for i in range(6):                                              # oldest first; the last one is the latest run
        started = timezone.now() - timedelta(days=6 - i)
        run = WatchRun.objects.create(started_at=started, status=WatchRun.Status.OK)
        WatchRun.objects.filter(pk=run.pk).update(started_at=started)
        SiteRun.objects.create(run=run, site=site, site_name=site.name, outcome=SiteRun.Outcome.OK, seen=40,
                               quality_metrics={"valid_count": 40, "price_coverage": 0.95 if i < 5 else price_now})
    SiteDrift.objects.create(site=site, baseline_shape=["a"], flagged=True, reason="structure changed")
    return site


def test_proactive_repair_needs_both_a_flagged_structure_and_a_degradation():
    from watcher.models import SiteDrift

    site = _degraded_site()
    assert config_repair.proactive_repair_due(site) and not config_repair.needs_repair(site)
    SiteDrift.objects.filter(site=site).update(flagged=False)
    assert not config_repair.proactive_repair_due(site)                       # degraded but the structure is the same
    SiteDrift.objects.filter(site=site).update(flagged=True)
    healthy = _degraded_site(price_now=0.95)
    healthy.name = "Sana"
    assert not config_repair.proactive_repair_due(healthy)                    # flagged but not degraded
    SiteHealth.objects.filter(site=site).update(paused=True)
    assert not config_repair.proactive_repair_due(site)                       # a paused site takes the reactive path
    SiteHealth.objects.filter(site=site).update(paused=False)
    SiteHealth.objects.filter(site=site).update(repair_checked_at=timezone.now())
    assert not config_repair.proactive_repair_due(site)                       # looked at a moment ago


def test_a_proactive_proposal_must_recover_what_the_degraded_metric_lost(live_on_its_own_host, monkeypatch):
    site = _degraded_site(_live_ids())
    proposal, msg = config_repair.propose_repair(site, live_on_its_own_host, proactive=True)
    assert proposal is not None, msg                  # the fixture parses with ~89% prices: 0.30 -> 0.89 recovers > 80%
    site2 = _degraded_site(_live_ids())
    site2.name = "Otra"
    site2.save()
    from watcher.services.run_quality import assess as real_assess

    def poor(listings, **kw):
        quality = real_assess(listings, **kw)
        quality.metrics["price_coverage"] = 0.4        # a replacement that barely beats 0.30
        return quality

    monkeypatch.setattr(config_repair, "assess_run_quality", poor)
    none, why = config_repair.propose_repair(site2, live_on_its_own_host, proactive=True)
    assert none is None and "does not recover enough" in why and not site2.config_proposals.exists()


def test_run_watch_repairs_a_degraded_site_proactively_and_leaves_a_healthy_one_alone(live_on_its_own_host):
    site = _degraded_site(_live_ids())
    healthy = _degraded_site(price_now=0.95)
    Site.objects.filter(pk=healthy.pk).update(name="Sana", base_url="https://sana.example")
    command = rw.Command()
    command.stdout = out = StringIO()
    command._repair([healthy, site], live_on_its_own_host)
    site.refresh_from_db()
    assert site.config_proposals.get().status == ConfigProposal.Status.APPLIED and "(automatic)" in out.getvalue()
    assert site.platform == Platform.OTHER and SiteHealth.objects.get(site=site).probation_runs_left >= 2
    assert not healthy.config_proposals.exists() and "Sana" not in out.getvalue()


def test_no_repair_for_a_site_paused_by_robots_txt():
    site = _paused_site()
    now = timezone.now()
    assert config_repair.needs_repair(site, now)
    SiteHealth.objects.filter(site=site).update(note="retry failed: RobotsDisallowed: https://x.test/Venta")
    assert not config_repair.needs_repair(site, now)


def test_unlinked_sale_catalog_is_rechecked_after_card_failure():
    site = _paused_site(_live_ids())
    SiteHealth.objects.filter(site=site).update(note="page 1: HTTP 200 + substantial body but no cards parsed")
    fetcher = _Fetcher({BASE: "<html></html>", BASE + "/Venta": fixture("mandia_sale_p1.html")})
    proposal, reason = config_repair.propose_repair(site, fetcher)
    assert proposal and proposal.page_url == BASE + "/Venta", reason
    assert proposal.found_again == proposal.known > 0 and not proposal.reviewed


def test_ccaccia_pending_area_only_config_reads_unit_type_without_changing_ids():
    from .test_synth import CCACCIA, CCACCIA_INDEX, _ccaccia

    spec, score = _ccaccia()
    spec["detail_fetch"] = {"enabled": True, "only_if_missing": ["total_m2"], "satisfied_by_any": True,
                            "fields": {"total_m2": synth.DETAIL_CANDIDATES["total_m2"][0]}}
    site = _paused_site()
    site.base_url = CCACCIA
    site.save()
    pending = ConfigProposal.objects.create(site=site, spec=spec, known=12, found_again=9, listings=12, with_price=11, complete=True)
    config_repair.apply_proposal(pending)
    site.refresh_from_db()
    pages = {pl.canonical_url: fixture("ccaccia_ficha_261.html") for pl in score.listings}
    pages[CCACCIA + CCACCIA_INDEX] = fixture("ccaccia_venta.html")
    adapter = config_repair.GenericConfigAdapter(site, config_repair.SiteClient(_Fetcher(pages), site))
    result = adapter.crawl()
    assert len(result.listings) == 12
    assert {pl.publication_id for pl in result.listings} == {pl.publication_id for pl in score.listings}
    assert all(pl.property_type == "Departamento" and pl.total_m2 == 60 for pl in result.listings)


def test_dlaurenzano_sale_route_without_homepage_links():
    site = _paused_site()
    site.base_url = "https://www.dlaurenzano.com"
    site.save()
    sale = site.base_url + "/propiedades/todas/venta"
    fetcher = _Fetcher({site.base_url: "<html></html>", sale: fixture("dlaurenzano_propiedades_venta.html")})
    proposal, reason = config_repair.propose_repair(site, fetcher)
    assert proposal and proposal.page_url == sale and proposal.listings == 10, reason
    assert proposal.quality.ok, proposal.quality.failures
    assert not proposal.reviewed


def test_stored_catalog_seed_stays_on_origin_and_missing_types_prevent_auto_apply():
    site = _paused_site(platform=Platform.OTHER)
    SiteHealth.objects.filter(site=site).update(note="page 1: HTTP 200 + substantial body but no cards parsed")
    SiteConfig.objects.create(site=site, spec={"enumeration": {"index_urls": ["//elsewhere.invalid", "/venta"]}})
    fetcher = _Fetcher({BASE: "<html></html>", BASE + "/venta": fixture("ccaccia_venta.html")})
    proposal, reason = config_repair.propose_repair(site, fetcher)
    assert proposal is None and "normalized item contract" in reason, reason
    assert not any("elsewhere.invalid" in url for url in fetcher.calls)
    assert not site.config_proposals.exists()
    assert not config_repair.needs_repair(site)
    assert config_repair.needs_repair(site, now=timezone.now() + timedelta(days=4))


@pytest.mark.parametrize("status", [404, 410, 403, 429, 503])
def test_known_catalog_only_retried_for_missing_homepage(status):
    site = _paused_site(_live_ids())
    SiteHealth.objects.filter(site=site).update(note="page 1: HTTP 200 + substantial body but no cards parsed")

    class MissingHome(_Fetcher):
        def get(self, url, **kwargs):
            if url.rstrip("/") == BASE:
                self.calls.append(url)
                return FakeResponse("missing", status_code=status)
            return super().get(url, **kwargs)

    fetcher = MissingHome({BASE + "/Venta": fixture("mandia_sale_p1.html")})
    proposal, reason = config_repair.propose_repair(site, fetcher)
    if status in (404, 410):
        assert proposal and proposal.found_again == proposal.known > 0, reason
    else:
        assert proposal is None and fetcher.calls == [BASE + "/robots.txt", BASE]
