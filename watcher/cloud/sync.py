"""Push local results to the cloud copy; pull the web viewer's triage back.

The laptop is the source of truth for everything it crawls. The only data
that flows cloud -> laptop is what the user does in the web viewer: triage
(seen / dismissed / note) and site requests (see site_requests.py).

Triage conflicts resolve by timestamp: each side stamps its own changes
(``Listing.triage_updated_at`` locally, ``triage.updated_at`` in the cloud,
set by a trigger for viewer writes), and a sync keeps the newer one.
Always pull before pushing so a web-side change isn't overwritten.
"""
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..models import Listing, ListingStatus, Observation, Site, SyncState, WatchRun
from ..normalize import compute_cost_per_m2
from ..services.matching import _candidates, all_matches
from ..services.price_history import price_points
from ..services.run_log import summarize
from .repairs import pull_proposal_decisions, push_proposals
from .site_requests import publish_candidates

RUNS_TO_PUSH = 100


@dataclass
class SyncReport:
    pushed: dict = field(default_factory=dict)   # table -> rows
    pulled_triage: int = 0
    applied_triage: int = 0
    repairs: list = field(default_factory=list)  # proposal decisions acted on

    def line(self):
        pushed = ", ".join(f"{k}={v}" for k, v in self.pushed.items())
        repairs = "".join(f"; {m}" for m in self.repairs)
        return (f"pushed [{pushed or 'nothing'}]; triage pulled={self.pulled_triage} "
                f"applied={self.applied_triage}{repairs}")


# -- watermarks ---------------------------------------------------------------

def _get(key):
    row = SyncState.objects.filter(key=key).first()
    return parse_datetime(row.value) if row and row.value else None


def _set(key, when):
    SyncState.objects.update_or_create(key=key, defaults={"value": when.isoformat()})


# -- JSON helpers -------------------------------------------------------------

def _j(value):
    """Make a value JSON-safe for PostgREST (Decimal -> str keeps precision)."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _row(**kwargs):
    return {k: _j(v) for k, v in kwargs.items()}


# -- push ---------------------------------------------------------------------

def site_rows():
    for site in Site.objects.select_related("health").order_by("id"):
        health = getattr(site, "health", None)
        yield _row(id=site.id, name=site.name, base_url=site.base_url, platform=site.platform,
                   enabled=site.enabled, paused=bool(health and health.paused),
                   last_run_at=health.last_run_at if health else None,
                   last_success_at=health.last_success_at if health else None,
                   note=(health.note if health else "") or "", synced_at=timezone.now())


def listing_rows():
    """Full rows for active/reserved listings (with match data), and short
    status-only rows for delisted ones (so the web shows them as gone)."""
    now = timezone.now()
    matches = {m.listing.id: m for m in all_matches()}
    full = []
    for listing in _candidates():
        obs = listing.recent_obs[0] if listing.recent_obs else None
        m = matches.get(listing.id)
        pct = m.price_change.pct if m and m.price_change and m.price_change.pct is not None else None
        full.append(_row(
            id=listing.id, site_id=listing.site_id, publication_id=listing.publication_id,
            canonical_url=listing.canonical_url, operation_type=listing.operation_type,
            property_type=listing.property_type, neighborhood=listing.neighborhood,
            address_block=listing.address_block, source_agency=listing.source_agency,
            status=listing.status, first_seen=listing.first_seen, last_seen=listing.last_seen,
            native_price=obs.native_price if obs else None,
            native_currency=(obs.native_currency if obs else "") or "",
            usd_price=obs.usd_price if obs else None, converted=bool(obs and obs.converted),
            cost_per_m2=compute_cost_per_m2(obs.usd_price, obs.match_m2) if obs else None,
            m2=obs.match_m2 if obs else None, surface_kind=(obs.surface_kind if obs else "") or "",
            rooms=obs.rooms if obs else None,
            is_match=m is not None, searches=m.searches if m else [],
            is_new=bool(m and m.is_new), price_change_pct=float(pct) if pct is not None else None,
            vs_area_pct=m.vs_area_pct if m else None,
            area_median=m.area.median if m and m.area else None,
            area_count=m.area.count if m and m.area else None, synced_at=now,
        ))
    gone = [_row(id=listing.id, site_id=listing.site_id, publication_id=listing.publication_id,
                 status=listing.status, last_seen=listing.last_seen, is_match=False, synced_at=now)
            for listing in Listing.objects.filter(status=ListingStatus.DELISTED)]
    return full, gone


def price_point_rows(since):
    """Change points for listings observed since ``since`` (all when None)."""
    obs = Observation.objects.all()
    if since:
        obs = obs.filter(scraped_at__gt=since)
    ids = set(obs.values_list("listing_id", flat=True).distinct())
    rows = []
    for listing in Listing.objects.filter(id__in=ids):
        for p in price_points(listing):
            rows.append(_row(listing_id=listing.id, at=p.at, price=p.price, currency=p.currency))
    return rows


def run_rows():
    runs = WatchRun.objects.exclude(status=WatchRun.Status.RUNNING).prefetch_related("site_runs")
    for run in runs[:RUNS_TO_PUSH]:
        yield _row(id=run.id, started_at=run.started_at, finished_at=run.finished_at,
                   trigger=run.trigger, status=run.status, summary=summarize(run),
                   sites=[{"name": sr.site_name, "outcome": sr.outcome, "seen": sr.seen,
                           "new": sr.new_count, "price_changes": sr.price_changes}
                          for sr in run.site_runs.all()])


def triage_rows(since):
    qs = Listing.objects.exclude(triage_updated_at=None)
    if since:
        qs = qs.filter(triage_updated_at__gt=since)
    return [_row(listing_id=li.id, seen=li.seen, dismissed_at=li.dismissed_at, note=li.note,
                 updated_at=li.triage_updated_at) for li in qs]


def push(client, report=None):
    report = report or SyncReport()
    started = timezone.now()
    viewers = [{"email": e} for e in settings.WATCHER.get("VIEWER_EMAILS", [])]
    if viewers:
        report.pushed["viewers"] = client.upsert("viewers", viewers, on_conflict="email")
    report.pushed["sites"] = client.upsert("sites", list(site_rows()))
    full, gone = listing_rows()
    report.pushed["listings"] = client.upsert("listings", full) + client.upsert("listings", gone)
    report.pushed["price_points"] = client.upsert(
        "price_points", price_point_rows(_get("prices_pushed_at")), on_conflict="listing_id,at")
    report.pushed["runs"] = client.upsert("runs", list(run_rows()))
    report.pushed["triage"] = client.upsert(
        "triage", triage_rows(_get("triage_pushed_at")), on_conflict="listing_id")
    report.pushed["candidates"] = publish_candidates(client)
    report.pushed["proposals"] = push_proposals(client)
    client.upsert("sync_meta", [_row(key="last_push_at", value=started.isoformat(),
                                     updated_at=started)], on_conflict="key")
    _set("prices_pushed_at", started)
    _set("triage_pushed_at", started)
    return report


# -- pull ---------------------------------------------------------------------

def pull_triage(client, report=None):
    """Apply web-side triage that is newer than the local state."""
    report = report or SyncReport()
    since = _get("triage_pulled_at")
    params = {"select": "listing_id,seen,dismissed_at,note,updated_at", "order": "updated_at.asc"}
    if since:
        params["updated_at"] = f"gt.{since.isoformat()}"
    rows = client.select("triage", params)
    report.pulled_triage = len(rows)
    newest = since
    for row in rows:
        updated = parse_datetime(row["updated_at"])
        newest = max(newest, updated) if newest else updated
        listing = Listing.objects.filter(pk=row["listing_id"]).first()
        if listing is None:
            continue
        if listing.triage_updated_at and listing.triage_updated_at >= updated:
            continue  # the laptop changed it more recently; push will win
        listing.seen = bool(row["seen"])
        listing.dismissed_at = parse_datetime(row["dismissed_at"]) if row["dismissed_at"] else None
        listing.note = row["note"] or ""
        listing.triage_updated_at = updated
        listing.save(update_fields=["seen", "dismissed_at", "note", "triage_updated_at"])
        report.applied_triage += 1
    if newest:
        _set("triage_pulled_at", newest)
    return report


def pull(client, report=None):
    """Everything the web wrote: triage, then decisions on repair proposals."""
    report = pull_triage(client, report)
    report.repairs = pull_proposal_decisions(client)
    return report


def sync(client):
    """Pull first (so web edits aren't overwritten), then push."""
    return push(client, pull(client))
