"""Retry a site that a parse anomaly paused (Issue #148).

An anomaly (a page with a body but no cards, a missing end sentinel) is often a one-off bad
response, and a paused site used to stay paused until a person ran ``--force-paused``. Now a run
retries it with its current adapter once ``RETRY_AFTER`` has passed since its last attempt, on
probation: the quality gates are re-checked before anything is written and alerts for its matches
are held. A success resumes it; a failure (another anomaly, or an exception such as a DNS error)
leaves it paused. A site paused by hand (no ``parse_anomaly``) is never retried.
"""
from django.utils import timezone

from ..job_limits import JOB_INTERVAL
from ..models import SiteHealth
from .site_quality import PROBATION_RUNS

RETRY_AFTER = JOB_INTERVAL


def due_for_retry(health, now=None):
    """True for a site paused by a parse anomaly whose last attempt is older than RETRY_AFTER."""
    now = now or timezone.now()
    if health is None or not (health.paused and health.parse_anomaly):
        return False
    return health.last_run_at is None or health.last_run_at <= now - RETRY_AFTER


def begin_retry(site):
    """Un-pause the site for one attempt, on probation. Returns what ``abort_retry`` needs."""
    health = SiteHealth.objects.get(site=site)
    snapshot = (health.probation_runs_left, health.note)
    SiteHealth.objects.filter(site=site).update(
        paused=False, probation_runs_left=max(health.probation_runs_left, PROBATION_RUNS))
    return snapshot


def abort_retry(site, snapshot, note=""):
    """The attempt crashed before ingest could decide: put the site back as it was."""
    probation, old_note = snapshot
    SiteHealth.objects.filter(site=site).update(
        paused=True, parse_anomaly=True, probation_runs_left=probation,
        last_run_at=timezone.now(), note=note or old_note)


def finish_retry(site, snapshot, report):
    """After ingest: a site that is still paused (re-anomalied) goes back to its old probation count,
    so a bad site never accumulates a fresh 3-run probation each attempt."""
    health = SiteHealth.objects.get(site=site)
    if getattr(report, "timed_out", False):
        probation, old_note = snapshot
        SiteHealth.objects.filter(site=site).update(
            paused=True, parse_anomaly=True, probation_runs_left=probation,
            note=old_note, last_run_at=timezone.now(),
        )
        return False
    if health.paused:
        SiteHealth.objects.filter(site=site).update(probation_runs_left=snapshot[0])
        return False
    return True
