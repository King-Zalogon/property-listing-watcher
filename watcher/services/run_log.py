"""Persist what each ``run_watch`` did (WatchRun + one SiteRun per site).

``run_watch`` calls start/record/finish; the UI reads ``summarize`` (flash
message after "Run now") and ``freshness`` (the "last checked" line).
"""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .. import logs
from ..models import SiteRun, WatchRun

# A run still "running" after this long was killed without closing its record
# (power loss, a hard kill): the next run closes it so history stays honest.
ABANDONED_AFTER = timedelta(hours=2)


def start_run(trigger=WatchRun.Trigger.CLI, site_filter="", fx=None):
    now = timezone.now()
    WatchRun.objects.filter(status=WatchRun.Status.RUNNING,
                            started_at__lt=now - ABANDONED_AFTER).update(
        status=WatchRun.Status.FAILED, finished_at=now,
        error="Interrupted: the process ended without finishing this run.")
    run = WatchRun.objects.create(
        trigger=trigger, site_filter=site_filter or "",
        fx_rate=fx.rate if fx else None, fx_source=fx.source if fx else "",
    )
    logs.set_run(run.id)
    logs.event("run_start", trigger=trigger, site_filter=site_filter or "")
    return run


def _outcome(report):
    if report.error:
        return SiteRun.Outcome.FAILED
    if report.anomaly:
        return SiteRun.Outcome.ANOMALY
    if getattr(report, "timed_out", False):
        return SiteRun.Outcome.TIMED_OUT
    if not report.complete or getattr(report, "quality_verdict", "ok") == "suspect":
        return SiteRun.Outcome.INCOMPLETE
    return SiteRun.Outcome.OK


def record_site(run, report):
    """Store one site's RunReport."""
    site_run = _store_site(run, report)
    with logs.bind(site=site_run.site_name):
        logs.event("site_run", outcome=site_run.outcome, verdict=site_run.quality_verdict, pages=site_run.pages_fetched,
                   requests=site_run.requests_attempted, retries=site_run.retry_count,
                   duration_s=round(site_run.duration_seconds, 2), seen=site_run.seen, new=site_run.new_count,
                   price_changes=site_run.price_changes, delisted=site_run.delisted,
                   coverage={k: site_run.quality_metrics.get(f"{k}_coverage")
                             for k in ("price", "area", "location", "type")},
                   error=site_run.error[:200])
    return site_run


def _store_site(run, report):
    return SiteRun.objects.create(
        run=run, site=report.site, site_name=report.site.name, outcome=_outcome(report),
        pages_fetched=report.pages_fetched, seen=report.seen,
        duration_seconds=report.duration_seconds,
        requests_attempted=report.requests_attempted,
        retry_count=report.retry_count, last_progress=report.last_progress,
        quality_verdict=report.quality_verdict,
        quality_metrics=report.quality_metrics,
        new_count=len(report.new_listings), price_changes=len(report.price_changes),
        reactivated=len(report.reactivated), reopened=len(report.reopened),
        delisted=len(report.delisted), note=report.note or "", error=report.error or "",
    )


def record_skipped(run, site):
    return SiteRun.objects.create(run=run, site=site, site_name=site.name,
                                  outcome=SiteRun.Outcome.SKIPPED, note="paused (anomaly)")


def finish_run(run, *, new_duplicate_flags=0, match_alerts=0, health_alerts=0, error=""):
    run.finished_at = timezone.now()
    run.current_site = ""
    run.current_site_started_at = None
    run.new_duplicate_flags = new_duplicate_flags
    run.match_alerts_sent = match_alerts
    run.health_alerts_sent = health_alerts
    run.error = error
    if error:
        run.status = WatchRun.Status.FAILED
    elif run.site_runs.exclude(outcome=SiteRun.Outcome.OK).exists():
        run.status = WatchRun.Status.PARTIAL
    else:
        run.status = WatchRun.Status.OK
    run.save()
    logs.event("run_finish", status=run.status, new_duplicate_flags=new_duplicate_flags, match_alerts=match_alerts,
               health_alerts=health_alerts, error=error[:200])
    return run


def summarize(run):
    """One-line human summary of a run, for the flash banner after "Run now"."""
    if run.status == WatchRun.Status.FAILED:
        return f"Run failed: {run.error}"
    parts = []
    for sr in run.site_runs.all():
        if sr.outcome == SiteRun.Outcome.SKIPPED:
            parts.append(f"{sr.site_name}: skipped (already paused)")
        elif sr.outcome == SiteRun.Outcome.ANOMALY:
            parts.append(f"{sr.site_name}: parse anomaly, paused")
        elif sr.outcome == SiteRun.Outcome.FAILED:
            parts.append(f"{sr.site_name}: failed ({sr.error})")
        elif sr.outcome == SiteRun.Outcome.TIMED_OUT:
            parts.append(f"{sr.site_name}: timed out after {sr.duration_seconds:.0f}s (delisting skipped)")
        else:
            text = (f"{sr.site_name}: {sr.seen} listings checked, {sr.new_count} new, "
                    f"{sr.price_changes} price changes")
            if sr.outcome == SiteRun.Outcome.INCOMPLETE:
                text += " (incomplete)"
            parts.append(text)
    return " | ".join(parts) if parts else "Run completed (no enabled sites)."


def freshness(now=None):
    """What the UI needs for a "last checked" line.

    ``stale`` mirrors the staleness alert: no finished, non-failed run within
    WATCHER["STALE_HOURS"]. None when nothing has ever run.
    """
    now = now or timezone.now()
    last = WatchRun.objects.exclude(status=WatchRun.Status.RUNNING).first()
    if last is None:
        return None
    last_good = (WatchRun.objects.filter(status__in=[WatchRun.Status.OK, WatchRun.Status.PARTIAL])
                 .first())
    stale_after = timedelta(hours=settings.WATCHER["STALE_HOURS"])
    return {
        "last": last,
        "last_good": last_good,
        "stale": last_good is None or now - last_good.finished_at > stale_after,
        "running": WatchRun.objects.filter(status=WatchRun.Status.RUNNING,
                                           started_at__gte=now - timedelta(hours=1)).exists(),
    }


def prune_runs(days, *, now=None, dry_run=False):
    """Delete run history older than ``days`` (the newest run is always kept)."""
    now = now or timezone.now()
    newest = WatchRun.objects.first()
    qs = WatchRun.objects.filter(started_at__lt=now - timedelta(days=days))
    if newest:
        qs = qs.exclude(pk=newest.pk)
    count = qs.count()
    if not dry_run:
        qs.delete()
    return count
