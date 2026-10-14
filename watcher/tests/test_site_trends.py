"""A site quietly getting worse is noticed (Issue #225): its latest complete run vs its own history."""
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.utils import timezone

from watcher.models import Notification, Platform, Site, SiteHealth, SiteRun, WatchRun
from watcher.notify.base import Notifier
from watcher.services import site_trends
from watcher.services.currency import FxRate
from watcher.services.health_alerts import run_operational_alerts


def _run(valid=70, area=0.9, price=1.0, **extra):
    q = {"valid_count": valid, "price_coverage": price, "area_coverage": area,
         "location_coverage": 1.0, "type_coverage": 1.0, **extra}
    return SimpleNamespace(seen=valid, quality_metrics=q)


def _history(n=8, **latest):
    """Newest first: ``latest`` overrides, then ``n`` steady earlier runs with a little noise."""
    return [_run(**latest)] + [_run(valid=70 + i % 3, area=0.88 + (i % 3) / 100) for i in range(n)]


def test_steady_numbers_are_not_degraded():
    assert site_trends.degradations(_history()) == []


def test_a_coverage_drop_is_flagged_with_its_usual_value():
    [issue] = site_trends.degradations(_history(area=0.45))
    assert issue.metric == "area" and issue.text() == "surface coverage 45% (usually 89%)"


def test_a_catalog_that_shrinks_is_flagged():
    [issue] = site_trends.degradations(_history(valid=40))
    assert issue.metric == "listings" and issue.text() == "listings 40 (usually 71)"


def test_small_or_usual_moves_are_not_flagged():
    assert site_trends.degradations(_history(valid=60)) == []           # 15% fewer: below the material drop
    assert site_trends.degradations(_history(area=0.80)) == []          # 9 points: below the material drop
    noisy = [_run(valid=40)] + [_run(valid=v) for v in (30, 90, 45, 100, 35, 80, 50, 95)]
    assert site_trends.degradations(noisy) == []                        # this site always swings this much


def test_no_verdict_without_enough_history():
    assert site_trends.degradations(_history(n=site_trends.MIN_BASELINE - 1, area=0.1)) == []
    assert site_trends.degradations(_history(n=site_trends.MIN_BASELINE, area=0.1)) != []


def test_runs_without_metrics_count_listings_only():
    old = [SimpleNamespace(seen=70, quality_metrics={}) for _ in range(8)]
    assert [i.metric for i in site_trends.degradations([_run(valid=30, area=0.1)] + old)] == ["listings"]


# -- the database side -------------------------------------------------------------------------------

@pytest.fixture
def site(db):
    s = Site.objects.create(name="Hakim", base_url="https://h.example", platform=Platform.TOKKO)
    SiteHealth.objects.create(site=s, last_success_at=timezone.now())
    return s


def _store(site, runs, outcome=SiteRun.Outcome.OK):
    """``runs`` newest first, as SiteRun rows one day apart."""
    now = timezone.now()
    for i, r in enumerate(runs):
        started = now - timedelta(days=i)
        run = WatchRun.objects.create(started_at=started, finished_at=started, status=WatchRun.Status.OK)
        SiteRun.objects.create(run=run, site=site, site_name=site.name, outcome=outcome, seen=r.seen,
                               quality_metrics=r.quality_metrics)


def test_only_complete_runs_count(site):
    _store(site, _history())
    run = WatchRun.objects.create(started_at=timezone.now() + timedelta(hours=1))
    SiteRun.objects.create(run=run, site=site, site_name=site.name, outcome=SiteRun.Outcome.INCOMPLETE,
                           seen=10, quality_metrics=_run(valid=10).quality_metrics)
    assert site_trends.degradations(site_trends.complete_runs(site)) == []


class Recording(Notifier):
    def __init__(self):
        self.sends = []

    def send(self, subject, items):
        self.sends.append((subject, list(items)))


FX = FxRate(rate=Decimal("1450"), source="x", as_of=date.today())


def test_degraded_alerts_once_then_recovers(site):
    _store(site, _history(area=0.45))
    n = Recording()
    assert run_operational_alerts([], FX, notifier=n) == 1
    item = n.sends[0][1][0]
    assert item.kind == "degraded" and item.title == "DEGRADED: Hakim"
    assert "surface coverage 45% (usually 89%)" in item.detail
    assert run_operational_alerts([], FX, notifier=n) == 0                 # persists: no repeat
    run = WatchRun.objects.create(started_at=timezone.now() + timedelta(hours=1))
    SiteRun.objects.create(run=run, site=site, site_name=site.name, outcome=SiteRun.Outcome.OK, seen=71,
                           quality_metrics=_run(valid=71, area=0.9).quality_metrics)
    assert run_operational_alerts([], FX, notifier=n) == 1
    assert n.sends[-1][1][0].title.startswith("RECOVERED: Hakim")
    assert not Notification.objects.filter(kind=Notification.Kind.DEGRADED).exists()


def test_a_paused_site_is_not_also_degraded(site):
    _store(site, _history(area=0.45))
    SiteHealth.objects.filter(site=site).update(paused=True)
    n = Recording()
    run_operational_alerts([], FX, notifier=n)
    assert [i.kind for _, items in n.sends for i in items] == ["site_paused"]


def test_sites_page_badge_and_health_page(client, django_user_model, site):
    _store(site, _history(area=0.45))
    client.force_login(django_user_model.objects.create_user("u", password="p"))
    page = client.get("/sites/").content.decode()
    assert f'href="/sites/{site.pk}/health/">Hakim</a>' in page
    assert 'title="surface coverage 45% (usually 89%)">degraded</span>' in page
    health = client.get(f"/sites/{site.pk}/health/").content.decode()
    assert "<li>surface coverage 45% (usually 89%)</li>" in health
    assert health.count("<tr>") == 1 + 9                                   # header + nine runs
    assert "100% / 45% / 100% / 100%" in health


def test_health_page_without_history(client, django_user_model, site):
    client.force_login(django_user_model.objects.create_user("u", password="p"))
    page = client.get(f"/sites/{site.pk}/health/").content.decode()
    assert "This site has not run yet." in page and "Not enough history yet: 0 earlier complete runs" in page
    assert client.get("/sites/999/health/").status_code == 404


def test_status_command_names_a_degraded_site(site):
    from io import StringIO

    from django.core.management import call_command

    _store(site, _history(area=0.45))
    out = StringIO()
    call_command("status", stdout=out)
    assert "DEGRADED: surface coverage 45% (usually 89%)" in out.getvalue()
    run = WatchRun.objects.create(started_at=timezone.now() + timedelta(hours=1))   # back to normal
    SiteRun.objects.create(run=run, site=site, site_name=site.name, outcome=SiteRun.Outcome.OK, seen=71,
                           quality_metrics=_run(valid=71, area=0.9).quality_metrics)
    out = StringIO()
    call_command("status", stdout=out)
    assert "DEGRADED" not in out.getvalue()
