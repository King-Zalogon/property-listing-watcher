"""Operational/health alerts: transition-in, no-repeat, once-on-recovery."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from watcher.models import Notification, Platform, Site, SiteHealth
from watcher.notify.base import Notifier
from watcher.services.currency import FxRate
from watcher.services.health_alerts import run_operational_alerts
from watcher.services.ingest import RunReport


class Recording(Notifier):
    def __init__(self):
        self.sends = []

    def send(self, subject, items):
        self.sends.append((subject, list(items)))


FRESH_FX = FxRate(rate=Decimal("1450"), source="x", as_of=date.today(), stale=False)


@pytest.fixture
def site(db):
    s = Site.objects.create(name="Hakim", base_url="https://h", platform=Platform.TOKKO)
    SiteHealth.objects.create(site=s, last_success_at=timezone.now())
    return s


def test_run_failure_alerts_on_transition_then_recovers(site):
    rep = RunReport(site=site)
    rep.error = "ConnectError: boom"
    n = Recording()
    assert run_operational_alerts([rep], FRESH_FX, notifier=n) == 1
    assert "health" in n.sends[0][0].lower()
    assert n.sends[0][1][0].kind == "run_failure"
    # persists -> no repeat
    assert run_operational_alerts([rep], FRESH_FX, notifier=Recording()) == 0
    # recovery (no error this run) -> one recovery alert, record cleared
    ok = RunReport(site=site)
    n2 = Recording()
    assert run_operational_alerts([ok], FRESH_FX, notifier=n2) == 1
    assert "RECOVERED" in n2.sends[0][1][0].title
    assert not Notification.objects.filter(kind="run_failure").exists()


def test_timed_out_run_does_not_emit_false_recovery(site):
    failed = RunReport(site=site, error="ConnectError: boom")
    run_operational_alerts([failed], FRESH_FX, notifier=Recording())

    timeout = RunReport(site=site, timed_out=True, note="budget exceeded")
    assert run_operational_alerts([timeout], FRESH_FX, notifier=Recording()) == 0
    assert Notification.objects.filter(kind="run_failure", key=str(site.id)).exists()

    recovered = RunReport(site=site)
    notifier = Recording()
    assert run_operational_alerts([recovered], FRESH_FX, notifier=notifier) == 1
    assert "RECOVERED" in notifier.sends[0][1][0].title


def test_site_paused_transition_and_resume(site):
    site.health.paused = True
    site.health.note = "no cards"
    site.health.save()
    assert run_operational_alerts([], FRESH_FX, notifier=Recording()) == 1
    assert run_operational_alerts([], FRESH_FX, notifier=Recording()) == 0  # no repeat
    site.health.paused = False
    site.health.save()
    n = Recording()
    assert run_operational_alerts([], FRESH_FX, notifier=n) == 1
    assert "RESUMED" in n.sends[0][1][0].title


def test_staleness_alert(site):
    site.health.last_success_at = timezone.now() - timedelta(hours=48)
    site.health.save()
    n = Recording()
    assert run_operational_alerts([], FRESH_FX, notifier=n) == 1
    assert n.sends[0][1][0].kind == "stale"
    # fresh success -> recovery
    site.health.last_success_at = timezone.now()
    site.health.save()
    assert run_operational_alerts([], FRESH_FX, notifier=Recording()) == 1


def test_fx_unavailable_then_restored(site):
    n = Recording()
    assert run_operational_alerts([], None, notifier=n) == 1
    assert n.sends[0][1][0].kind == "fx_unavailable"
    assert run_operational_alerts([], None, notifier=Recording()) == 0  # persists
    n2 = Recording()
    assert run_operational_alerts([], FRESH_FX, notifier=n2) == 1  # restored
    assert "restored" in n2.sends[0][1][0].title.lower()


def test_healthy_state_sends_nothing(site):
    assert run_operational_alerts([RunReport(site=site)], FRESH_FX, notifier=Recording()) == 0
