"""status command, heartbeat digest, and observation retention."""
from datetime import timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from watcher.models import (
    Currency,
    Listing,
    ListingStatus,
    Observation,
    Operation,
    Platform,
    Site,
    SiteHealth,
)
from watcher.notify.base import Notifier
from watcher.services.health_alerts import send_heartbeat
from watcher.services.retention import prune_observations


class Recording(Notifier):
    def __init__(self):
        self.sends = []

    def send(self, subject, items):
        self.sends.append((subject, list(items)))


@pytest.fixture
def site(db):
    s = Site.objects.create(name="Hakim", base_url="https://h", platform=Platform.TOKKO)
    SiteHealth.objects.create(site=s, last_run_at=timezone.now(), last_success_at=timezone.now())
    return s


def _listing(site, pid):
    return Listing.objects.create(
        site=site, publication_id=pid, canonical_url=f"https://h/{pid}",
        operation_type=Operation.SALE, property_type="Departamento",
        neighborhood="Villa Urquiza", status=ListingStatus.ACTIVE,
    )


def test_status_reports_per_site(site):
    l = _listing(site, "1")
    Observation.objects.create(listing=l, native_price=Decimal("60000"), native_currency=Currency.USD)
    out = StringIO()
    call_command("status", stdout=out)
    text = out.getvalue()
    assert "[Hakim]" in text
    assert "active=1" in text
    assert "Current stored-criteria matches:" in text


def test_heartbeat_sends_one_digest(site):
    n = Recording()
    send_heartbeat(notifier=n)
    assert len(n.sends) == 1
    assert "alive" in n.sends[0][1][0].title.lower()
    assert "site(s) enabled" in n.sends[0][1][0].detail


# --- retention ---

def _obs(listing, days_ago):
    o = Observation.objects.create(
        listing=listing, native_price=Decimal("60000"), native_currency=Currency.USD,
    )
    Observation.objects.filter(pk=o.pk).update(
        scraped_at=timezone.now() - timedelta(days=days_ago)
    )
    return o


def test_prune_keeps_minimum_and_window_and_latest(site):
    l = _listing(site, "1")
    # 3 recent (within window) + 12 very old observations
    for d in (0, 1, 2):
        _obs(l, d)
    for d in range(700, 712):
        _obs(l, d)
    before = l.observations.count()
    pruned = prune_observations(keep=10, days=550)
    after = l.observations.count()
    assert before == 15
    # keep >= 10 most-recent (the 3 recent + 7 of the old) -> 5 old beyond both removed
    assert after == 10
    assert pruned == 5
    # latest still present
    latest = l.observations.order_by("-scraped_at").first()
    assert latest is not None


def test_prune_never_deletes_sole_observation(site):
    l = _listing(site, "1")
    _obs(l, 900)  # single, ancient observation
    assert prune_observations(keep=1, days=1) == 0
    assert l.observations.count() == 1


def test_shared_state_is_refused_unless_enabled(settings):
    """Restoring the cloud checkpoint over the laptop's DB wiped manual work (2026-10-10): opt-in only."""
    import pytest
    from django.core.management import call_command
    from django.core.management.base import CommandError

    settings.WATCHER = {**settings.WATCHER, "SHARED_STATE_ENABLED": False}
    with pytest.raises(CommandError, match="run `cycle` without --shared-state"):
        call_command("cycle", "--shared-state")


def test_sqlite_waits_for_a_busy_writer_instead_of_failing_at_once():
    """A command run during the scheduled crawl must wait for its write, not fail in 5 s (2026-10-10)."""
    from django.conf import settings

    assert settings.DATABASES["default"]["OPTIONS"]["timeout"] >= 30
