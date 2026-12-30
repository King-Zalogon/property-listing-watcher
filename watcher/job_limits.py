"""Eligibility checks only. The caller decides when to start a cycle."""
from datetime import timedelta

from django.utils import timezone

JOB_INTERVAL = timedelta(hours=1)


def cycle_step_due(last_run, every_days, now=None):
    """Keep disabled steps off and cap positive legacy day settings at one hour."""
    if every_days <= 0:
        return False
    interval = min(JOB_INTERVAL, timedelta(days=every_days))
    return last_run is None or (now or timezone.now()) >= last_run + interval
