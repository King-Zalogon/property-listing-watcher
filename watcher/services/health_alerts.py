"""Operational (health) alerts — make silence trustworthy.

Distinct from match alerts (different kinds + a "health" subject prefix) so the
user can always tell "running fine, nothing matched" from "something is wrong".
Each check is a failing/healthy boolean; we alert on the **transition into**
failure (record a Notification) and **once on recovery** (delete it), so a
persistent failure does not re-alert every run.
"""
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db.models import Max
from django.utils import timezone

from ..models import Listing, Notification, Site, SiteHealth
from ..notify import AlertItem, build_notifier
from .drift import flagged_sites
from .site_trends import degraded_sites


@dataclass
class _Check:
    kind: str
    key: str
    failing: bool
    fail_item: AlertItem
    recover_item: AlertItem


def is_stale(health, now, stale_hours):
    """A site is stale if it has run before but not succeeded within the window."""
    if health is None:
        return False
    cutoff = now - timedelta(hours=stale_hours)
    if health.last_success_at is not None:
        return health.last_success_at < cutoff
    # never succeeded but has attempted runs that are old -> stale
    return health.last_run_at is not None and health.last_run_at < cutoff


def _checks(reports, fx, now):
    cfg = settings.WATCHER
    checks = []

    # Per-site run failure (an exception during crawl, captured in the report).
    for r in reports:
        s = r.site
        timed_out = getattr(r, "timed_out", False)
        failed = bool(r.error) or timed_out
        title = f"RUN TIMED OUT: {s.name}" if timed_out else f"RUN FAILED: {s.name}"
        detail = r.note if timed_out else r.error or ""
        checks.append(_Check(
            Notification.Kind.RUN_FAILURE, str(s.id), failed,
            AlertItem("run_failure", title, detail, s.base_url),
            AlertItem("run_failure", f"RECOVERED: {s.name} run succeeded", "", s.base_url),
        ))

    # Per enabled site: paused (parse anomaly) + staleness, from current DB state.
    enabled = list(Site.objects.filter(enabled=True).select_related("health"))
    degraded = degraded_sites(enabled)
    drifted = flagged_sites(enabled)
    for s in enabled:
        health = getattr(s, "health", None)
        paused = bool(health and health.paused)
        checks.append(_Check(
            Notification.Kind.SITE_PAUSED, str(s.id), paused,
            AlertItem("site_paused", f"PAUSED: {s.name} (parse anomaly)",
                      (health.note if health else ""), s.base_url),
            AlertItem("site_paused", f"RESUMED: {s.name} no longer paused", "", s.base_url),
        ))
        stale = is_stale(health, now, cfg["STALE_HOURS"])
        last = health.last_success_at if health else None
        checks.append(_Check(
            Notification.Kind.STALE, str(s.id), stale,
            AlertItem("stale", f"STALE: {s.name} no success in >{cfg['STALE_HOURS']}h",
                      f"last success: {last}", s.base_url),
            AlertItem("stale", f"RECOVERED: {s.name} ran successfully", "", s.base_url),
        ))

        # Quietly getting worse (Issue #225): below its own usual listings or field coverage.
        issues = [] if paused else degraded.get(s.id, [])
        checks.append(_Check(
            Notification.Kind.DEGRADED, str(s.id), bool(issues),
            AlertItem("degraded", f"DEGRADED: {s.name}", "; ".join(i.text() for i in issues), s.base_url),
            AlertItem("degraded", f"RECOVERED: {s.name} back to its usual numbers", "", s.base_url),
        ))

        # The catalog page changed shape (Issue #250): a warning before any parser fails.
        checks.append(_drift_check(s, drifted, paused))

    # FX availability (global). Unavailable = no rate, or a cached rate too old.
    fx_bad = fx is None or (
        getattr(fx, "stale", False)
        and (now.date() - fx.as_of).days > cfg["FX_STALE_DAYS"]
    )
    checks.append(_Check(
        Notification.Kind.FX_UNAVAILABLE, "global", fx_bad,
        AlertItem("fx_unavailable", "FX rate unavailable",
                  "ARS conversions are running on a stale/absent rate.", ""),
        AlertItem("fx_unavailable", "FX rate restored", "", ""),
    ))
    return checks


def _drift_check(site, drifted, paused):
    reason = drifted.get(site.id, "") if not paused else ""
    return _Check(
        Notification.Kind.DRIFT, str(site.id), bool(reason),
        AlertItem("drift", f"STRUCTURE CHANGED: {site.name}", reason, site.base_url),
        AlertItem("drift", f"RECOVERED: {site.name} page structure is back to normal", "", site.base_url),
    )


def run_drift_alerts(notifier=None):
    """Only the structure-change alerts (what the canary crawl can learn between full runs). Returns count."""
    enabled = list(Site.objects.filter(enabled=True).select_related("health"))
    drifted = flagged_sites(enabled)
    checks = [_drift_check(s, drifted, bool(getattr(s, "health", None) and s.health.paused)) for s in enabled]
    return _emit(checks, notifier)


def run_operational_alerts(reports, fx, notifier=None, *, now=None):
    """Emit health alerts on transition; clear + emit recovery once. Returns count."""
    now = now or timezone.now()
    return _emit(_checks(reports, fx, now), notifier)


def _emit(checks, notifier):
    events = []
    for c in checks:
        exists = Notification.objects.filter(kind=c.kind, key=c.key).exists()
        if c.failing and not exists:
            events.append(c.fail_item)
            Notification.objects.create(kind=c.kind, key=c.key)
        elif not c.failing and exists:
            events.append(c.recover_item)
            Notification.objects.filter(kind=c.kind, key=c.key).delete()
    if events:
        notifier = notifier or build_notifier()
        notifier.send(f"⚠ Property Watcher health: {len(events)} change(s)", events)
    return len(events)


def heartbeat_summary():
    """A one-line positive proof-of-life summary."""
    from .matching import all_matches

    sites = Site.objects.filter(enabled=True).count()
    listings = Listing.objects.count()
    last = SiteHealth.objects.aggregate(m=Max("last_success_at"))["m"]
    matches = len(all_matches())
    return (
        f"{sites} site(s) enabled, {listings} listing(s) tracked, "
        f"last success {last}, {matches} current match(es)."
    )


def send_heartbeat(notifier=None):
    """Send a positive 'still alive' digest (its absence is the dead-air signal)."""
    item = AlertItem("heartbeat", "Property Watcher is alive", heartbeat_summary(), "")
    (notifier or build_notifier()).send("Property Watcher heartbeat", [item])
    return item
