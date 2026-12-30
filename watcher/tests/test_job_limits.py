from datetime import timedelta

import pytest
from django.utils import timezone

from watcher.job_limits import cycle_step_due


@pytest.mark.parametrize("days", [1, 7])
def test_cycle_limit(days):
    start = timezone.now()
    assert not cycle_step_due(start, days, start + timedelta(seconds=3599))
    assert cycle_step_due(start, days, start + timedelta(hours=1))
    assert not cycle_step_due(None, 0)
    assert cycle_step_due(start, 0.01, start + timedelta(minutes=15))


@pytest.mark.parametrize("failures,hours", [(0, 720), (1, 6), (6, 168), (3, -1)])
def test_pending_detail_migration(match_world, failures, hours):
    from importlib import import_module
    from types import SimpleNamespace

    from django.apps import apps
    from django.db import connection

    from watcher.models import DetailRefresh

    attempt = timezone.now() - timedelta(minutes=10)
    original = attempt + timedelta(hours=hours)
    row = DetailRefresh.objects.create(listing=match_world, failures=failures, retry_at=original)
    migration = import_module("watcher.migrations.0049_shorten_detail_retries")
    migration.shorten_retries(apps, SimpleNamespace(connection=connection))
    row.refresh_from_db()
    assert row.retry_at == (attempt + timedelta(hours=1) if failures and hours > 0 else original)
