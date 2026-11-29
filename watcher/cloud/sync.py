"""Push local results to the cloud copy; pull the web viewer's triage back.

The laptop is the source of truth for everything it crawls. The only data
that flows cloud -> laptop is what the user does in the web viewer: triage
(seen / dismissed / note), the search criteria (the filters, Issue #110) and site
requests (see site_requests.py).

Triage conflicts resolve by timestamp: each side stamps its own changes
(``Listing.triage_updated_at`` locally, ``triage.updated_at`` in the cloud,
set by a trigger for viewer writes), and a sync keeps the newer one.
Always pull before pushing so a web-side change isn't overwritten.

Filters and triage belong to a person (Issue #156): the laptop mirrors the owner's rows
(``PW_OWNER_EMAIL``, resolved to an auth user id through ``user_id_for_email``) and writes their
``user_id`` explicitly; other people's rows are left alone.
"""
import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..identity.market import market_facts
from ..models import (
    Currency,
    Listing,
    ListingPlaces,
    ListingStatus,
    ListingValuation,
    Observation,
    Operation,
    SearchCriteria,
    Site,
    SyncState,
    ValuationRun,
    WatchRun,
)
from ..normalize import compute_cost_per_m2
from ..services.matching import (
    _attach_area,
    _build_match,
    _candidates,
    area_medians,
    merge_matches,
)
from ..services.price_history import price_points
from ..services.run_log import summarize
from ..version import get_version
from .client import CloudError
from .digests import send_digests
from .repairs import pull_proposal_decisions, push_proposals
from .site_requests import publish_candidates

RUNS_TO_PUSH = 100


@dataclass
class SyncReport:
    pushed: dict = field(default_factory=dict)   # table -> rows
    pulled_triage: int = 0
    applied_triage: int = 0
    applied_criteria: int = 0   # web edits to a search applied locally
    imported_criteria: int = 0  # searches created on the web, imported as local rows
    repairs: list = field(default_factory=list)  # proposal decisions acted on
    warnings: list = field(default_factory=list)  # a part of the sync was skipped, the rest ran

    def line(self):
        pushed = ", ".join(f"{k}={v}" for k, v in self.pushed.items())
        repairs = "".join(f"; {m}" for m in self.repairs) + "".join(f"; WARNING {w}" for w in self.warnings)
        criteria = (f"; criteria applied={self.applied_criteria} imported={self.imported_criteria}"
                    if self.applied_criteria or self.imported_criteria else "")
        return (f"pushed [{pushed or 'nothing'}]; triage pulled={self.pulled_triage} "
                f"applied={self.applied_triage}{criteria}{repairs}")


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


NO_VALUATION = {"estimate_usd": None, "estimate_low_usd": None, "estimate_high_usd": None}


def shown_valuations():
    """{listing id: estimate columns} from the latest valuation run, only if it passed its gate
    (Issue #233): a model that failed its backtest shows nothing rather than wrong numbers.

    Flags only (``run.flags_shown``, option B, 2026-10-14): just the interval's floor, and
    ``listing_rows`` keeps it only on listings priced under it. The viewer then says "below expected"
    with no estimate or range, and the cloud never holds a price the model can't stand behind."""
    run = ValuationRun.objects.order_by("-created_at", "-id").first()
    if run is None or not (run.passed or run.flags_shown):
        return {}
    if not run.passed:
        return {v.listing_id: {**NO_VALUATION, "estimate_low_usd": v.low_usd}
                for v in ListingValuation.objects.filter(run=run)}
    return {v.listing_id: {"estimate_usd": v.estimate_usd, "estimate_low_usd": v.low_usd,
                           "estimate_high_usd": v.high_usd}
            for v in ListingValuation.objects.filter(run=run)}


def _valuation_for(listing_id, valuations, usd_price):
    """The estimate columns for one row; a flags-only floor only where the price is under it."""
    v = valuations.get(listing_id, NO_VALUATION)
    if v["estimate_usd"] is None and v["estimate_low_usd"] is not None:
        if usd_price is None or not usd_price < v["estimate_low_usd"]:
            return NO_VALUATION
    return v


_NO_PLACES = {"subte_m": None, "subte_name": "", "tren_m": None, "tren_name": "", "metrobus_m": None,
              "park_m": None, "park_name": "", "park_ha": None}


def _places_columns(p):
    """The nearest-places columns of a listing (Issue #236); all empty when it has none."""
    if p is None:
        return _NO_PLACES
    return {"subte_m": p.subte_m, "subte_name": p.subte_name, "tren_m": p.tren_m, "tren_name": p.tren_name,
            "metrobus_m": p.metrobus_m, "park_m": p.park_m, "park_name": p.park_name, "park_ha": p.park_ha}


def listing_rows():
    """Full rows for active/reserved listings (with match data), and short
    status-only rows for delisted ones (so the web shows them as gone)."""
    now = timezone.now()
    candidates = _candidates()
    owner_matches = {m.listing.id: m for m in merge_matches(
        SearchCriteria.objects.filter(enabled=True).order_by("id"), candidates)}
    medians = area_medians(candidates)
    market = market_facts()
    valuations = shown_valuations()
    places = {p.listing_id: p for p in ListingPlaces.objects.all()}
    full = []
    for listing in candidates:
        obs = listing.recent_obs[0] if listing.recent_obs else None
        owned = owner_matches.get(listing.id)        # the owner's matches (is_match / searches)
        # New / price change / area comparison belong to the listing, not to a person: every active
        # listing carries them, so each person's matches (user_matches) can show them.
        m = owned
        if m is None and obs is not None:
            m = _build_match(listing)
            _attach_area(m, medians)
        pct = m.price_change.pct if m and m.price_change and m.price_change.pct is not None else None
        full.append(_row(
            id=listing.id, site_id=listing.site_id, publication_id=listing.publication_id,
            canonical_url=listing.canonical_url, operation_type=listing.operation_type,
            property_type=listing.property_type, neighborhood=listing.neighborhood,
            neighborhood_source=listing.neighborhood_source, lat=listing.lat, lon=listing.lon,
            **_places_columns(places.get(listing.id)),
            **_valuation_for(listing.id, valuations, obs.usd_price if obs else None),
            address_block=listing.address_block, source_agency=listing.source_agency,
            property_id=listing.property_id,
            market_since=market.get(listing.id, (listing.first_seen, False))[0],
            relisted=market.get(listing.id, (listing.first_seen, False))[1],
            status=listing.status, first_seen=listing.first_seen, last_seen=listing.last_seen,
            native_price=obs.native_price if obs else None,
            native_currency=(obs.native_currency if obs else "") or "",
            usd_price=obs.usd_price if obs else None, converted=bool(obs and obs.converted),
            cost_per_m2=compute_cost_per_m2(obs.usd_price, obs.match_m2) if obs else None,
            m2=obs.match_m2 if obs else None, surface_kind=(obs.surface_kind if obs else "") or "",
            rooms=obs.rooms if obs else None,
            expensas_ars=obs.expensas_ars if obs else None,
            age_years=obs.age_years if obs else None,
            a_estrenar=obs.a_estrenar if obs else None,
            garage=obs.garage if obs else None,
            balcony=obs.balcony if obs else None,
            terrace=obs.terrace if obs else None,
            floor=(obs.floor if obs else "") or "",
            disposition=(obs.disposition if obs else "") or "",
            orientation=(obs.orientation if obs else "") or "",
            apto_credito=obs.apto_credito if obs else None,
            amenities=obs.amenities if obs else None,
            bathrooms=obs.bathrooms if obs else None,
            covered_m2=obs.covered_m2 if obs else None,
            total_m2=obs.total_m2 if obs else None,
            attribute_sources=(obs.attribute_sources if obs else {}) or {},
            is_match=owned is not None, searches=owned.searches if owned else [],
            is_new=bool(m and m.is_new), price_change_pct=float(pct) if pct is not None else None,
            vs_area_pct=m.vs_area_pct if m else None,
            area_median=m.area.median if m and m.area else None,
            area_count=m.area.count if m and m.area else None, synced_at=now,
        ))
    gone = [_row(id=listing.id, site_id=listing.site_id, publication_id=listing.publication_id,
                 status=listing.status, last_seen=listing.last_seen, is_match=False, synced_at=now)
            for listing in Listing.objects.filter(status=ListingStatus.DELISTED)]
    return full, gone


def market_index_rows(weeks=12):
    """The latest ``weeks`` weeks of the market index (Issue #234), as cloud rows."""
    from ..models import MarketIndex

    ends = sorted(set(MarketIndex.objects.values_list("week_end", flat=True)), reverse=True)[:weeks]
    now = timezone.now()
    return [_row(week_end=m.week_end, barrio=m.barrio, kind=m.kind, active=m.active,
                 usd_m2_median=m.usd_m2_median, usd_m2_p25=m.usd_m2_p25, usd_m2_p75=m.usd_m2_p75,
                 new_units=m.new, removed=m.removed, cut_share=m.cut_share,
                 dom_median_days=m.dom_median_days, cut_median_pct=m.cut_median_pct, synced_at=now)
            for m in MarketIndex.objects.filter(week_end__in=ends)]


def _push_market_index(client, report):
    """Upsert the index; a project without the table yet (migration 20261015000000 not applied)
    gets a note, not a failed push: everything else still syncs."""
    rows = market_index_rows()
    if not rows:
        return 0
    try:
        return client.upsert("market_index", rows, on_conflict="week_end,barrio,kind")
    except CloudError as exc:
        report.warnings.append("market index not pushed: apply supabase/migrations/20261015000000_market_index.sql and "
                               "20261016030000_market_cut_median.sql "
                               f"in the SQL Editor ({str(exc)[:120]})")
        return 0


METRIC_RUNS_TO_PUSH = 1500


def site_run_metric_rows(limit=METRIC_RUNS_TO_PUSH):
    """The latest per-site run metrics (Issue #225) as cloud rows: counts and coverage only, no listing data."""
    from ..models import SiteRun

    rows = []
    for sr in SiteRun.objects.select_related("run").order_by("-id")[:limit]:
        q = sr.quality_metrics or {}
        rows.append(_row(
            id=sr.id, run_id=sr.run_id, site_id=sr.site_id, site_name=sr.site_name, at=sr.run.started_at,
            outcome=sr.outcome, verdict=sr.quality_verdict, pages=sr.pages_fetched,
            requests=sr.requests_attempted, retries=sr.retry_count, http_errors=q.get("http_errors", 0),
            duration_s=round(sr.duration_seconds or 0, 2), seen=sr.seen, valid=q.get("valid_count"),
            price_cov=q.get("price_coverage"), area_cov=q.get("area_coverage"),
            location_cov=q.get("location_coverage"), type_cov=q.get("type_coverage"),
            new_n=sr.new_count, price_cuts=sr.price_changes, delisted=sr.delisted, synced_at=timezone.now()))
    return rows


def _push_site_run_metrics(client, report):
    """Upsert the metrics; a project without the table yet (migration 20261018000000) gets a note, not a
    failed push: everything else still syncs."""
    rows = site_run_metric_rows()
    if not rows:
        return 0
    try:
        return client.upsert("site_run_metrics", rows, on_conflict="id")
    except CloudError as exc:
        report.warnings.append("site run metrics not pushed: apply "
                               "supabase/migrations/20261018000000_site_run_metrics.sql "
                               f"in the SQL Editor ({str(exc)[:120]})")
        return 0


def agency_rows():
    """Per-agency price behaviour (Issue #235) as cloud rows."""
    from ..market.agency import agency_behavior

    now = timezone.now()
    return [_row(synced_at=now, **r) for r in agency_behavior()]


def _push_agency_behavior(client, report):
    """Upsert the agencies; the cloud table is replaced by what is computed now (an agency that fell under the
    minimum is removed). A project without the table (migration 20261016020000) gets a note, not a failed push."""
    rows = agency_rows()
    try:
        written = client.upsert("agency_behavior", rows, on_conflict="agency") if rows else 0
        keep = {r["agency"] for r in rows}
        stale = [r["agency"] for r in client.select("agency_behavior", {"select": "agency"}) if r["agency"] not in keep]
        if stale:
            client.delete("agency_behavior", {"agency": "in.(" + ",".join(f'"{a}"' for a in stale) + ")"})
        return written
    except CloudError as exc:
        report.warnings.append("agency behaviour not pushed: apply "
                               "supabase/migrations/20261016020000_agency_behavior.sql "
                               f"in the SQL Editor ({str(exc)[:120]})")
        return 0


def fx_rows():
    """The latest stored quote of each kind (Issue #237) as cloud rows."""
    from ..models import FxDaily

    now, rows = timezone.now(), []
    for kind in FxDaily.Kind.values:
        fx = FxDaily.objects.filter(kind=kind).order_by("-date").first()
        if fx:
            rows.append(_row(kind=kind, day=fx.date.isoformat(), buy=fx.buy, sell=fx.sell, source=fx.source,
                             synced_at=now))
    return rows


def uva_row():
    """The newest UVA value (Issue #237) as an fx_latest row (ARS per UVA in both buy and sell), or None."""
    from ..models import UvaDaily

    u = UvaDaily.objects.order_by("-date").first()
    if u is None:
        return None
    return _row(kind="uva", day=u.date.isoformat(), buy=u.value, sell=u.value, source=u.source,
                synced_at=timezone.now())


def _push_fx(client, report):
    """Upsert the latest quotes, then the UVA in its own call: a project that has fx_latest but not yet the
    migration that admits 'uva' (20261025000000) still gets the dollar. A missing table or kind is a note."""
    written = 0
    rows = fx_rows()
    try:
        written += client.upsert("fx_latest", rows, on_conflict="kind") if rows else 0
    except CloudError as exc:
        report.warnings.append("FX quotes not pushed: apply supabase/migrations/20261024000000_fx_latest.sql "
                               f"in the SQL Editor ({str(exc)[:120]})")
        return 0
    row = uva_row()
    if row:
        try:
            written += client.upsert("fx_latest", [row], on_conflict="kind")
        except CloudError as exc:
            report.warnings.append("UVA not pushed: apply supabase/migrations/20261025000000_fx_latest_uva.sql "
                                   f"in the SQL Editor ({str(exc)[:120]})")
    return written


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


def owner_id(client, report=None):
    """auth user id of the owner (``PW_OWNER_EMAIL``, else the first viewer), or None with a warning:
    then the per-person tables (triage, criteria) are skipped and retried on the next sync."""
    cached = getattr(client, "_owner_id", None)
    if cached:
        return cached
    email = (settings.WATCHER.get("OWNER_EMAIL") or "").strip() or next(
        (e for e in settings.WATCHER.get("VIEWER_EMAILS", []) if e), "")
    problem = ""
    if not email:
        problem = "set PW_OWNER_EMAIL (or PW_VIEWER_EMAILS)"
    else:
        try:
            uid = client.rpc("user_id_for_email", {"p_email": email})
        except CloudError as exc:
            uid, problem = None, f"user_id_for_email failed ({exc})"
        else:
            if not uid:
                problem = f"no account for {email} in Supabase Auth"
    if problem:
        if report is not None:
            report.warnings.append(f"owner not resolved, triage and criteria skipped: {problem}")
        return None
    client._owner_id = uid
    return uid


def triage_rows(since, owner):
    qs = Listing.objects.exclude(triage_updated_at=None)
    if since:
        qs = qs.filter(triage_updated_at__gt=since)
    return [_row(listing_id=li.id, user_id=owner, seen=li.seen, dismissed_at=li.dismissed_at, note=li.note,
                 updated_at=li.triage_updated_at) for li in qs]


def _pair(low, high):
    """The cloud rejects max < min (a CHECK); an inconsistent local row must not abort the sync."""
    return (low, None) if low is not None and high is not None and high < low else (low, high)


def criteria_rows(since=None, owner=None):
    qs = SearchCriteria.objects.order_by("id")
    if since:
        qs = qs.filter(updated_at__gt=since)
    for c in qs:
        price_min, price_max = _pair(c.price_min, c.price_max)
        m2_min, m2_max = _pair(c.m2_min, c.m2_max)
        rooms_min, rooms_max = _pair(c.rooms_min, c.rooms_max)
        yield _row(id=c.id, user_id=owner, name=(c.name or "My search")[:120], enabled=c.enabled,
                   neighborhoods=[str(n) for n in (c.neighborhoods or [])][:50],
                   operation_type=c.operation_type, price_currency=c.price_currency,
                   price_min=price_min, price_max=price_max, m2_min=m2_min, m2_max=m2_max,
                   property_types=[str(t) for t in (c.property_types or [])][:50],
                   rooms_min=rooms_min, rooms_max=rooms_max, deleted=False, updated_at=c.updated_at)


def _prune_criteria(client, owner):
    """Drop the owner's cloud rows of searches that no longer exist locally (deleted on the laptop)."""
    local = set(SearchCriteria.objects.values_list("id", flat=True))
    cloud = [r["id"] for r in client.select(
        "search_criteria", {"select": "id", "id": "gt.0", "user_id": f"eq.{owner}"})]
    gone = [i for i in cloud if i not in local]
    if gone:
        client.delete("search_criteria", {"id": "in.(" + ",".join(str(i) for i in gone) + ")"})
    return len(gone)


def user_match_sets(client, report=None):
    """``{user_id: {listing_id: [search names]}}`` for the owner (local searches) and everyone else
    (their cloud searches). A person with no enabled search has no entry. None when the owner cannot
    be resolved (then nothing is computed or deleted)."""
    owner = owner_id(client, report)
    if not owner:
        return None
    candidates = _candidates()
    sets = {}
    mine = merge_matches(SearchCriteria.objects.filter(enabled=True).order_by("id"), candidates)
    if mine:
        sets[owner] = {m.listing.id: list(m.searches) for m in mine}
    for user_id, searches in other_users_searches(client, report).items():
        matches = merge_matches(searches, candidates, search_id=lambda c: c.cloud_id)
        if matches:
            sets[user_id] = {m.listing.id: list(m.searches) for m in matches}
    return sets


def push_user_matches(client, report=None, sets=None):
    """Make the cloud's ``user_matches`` equal the computed sets, writing only the difference: new or
    changed rows are upserted and rows that no longer match (or a person who removed every search) are
    deleted. Returns the number of rows written."""
    report = report or SyncReport()
    sets = user_match_sets(client, report) if sets is None else sets
    if sets is None:
        return 0
    try:
        existing = {}
        for row in client.select("user_matches", {"select": "user_id,listing_id,searches"}):
            existing.setdefault(row["user_id"], {})[row["listing_id"]] = list(row["searches"] or [])
    except CloudError as exc:      # the table is not there yet: the rest of the sync still runs
        report.warnings.append(f"user matches not pushed ({exc})")
        return 0
    upserts, deletes = [], {}
    for user_id, wanted in sets.items():
        have = existing.get(user_id, {})
        upserts += [_row(user_id=user_id, listing_id=lid, searches=names, updated_at=timezone.now())
                    for lid, names in wanted.items() if have.get(lid) != names]
        for lid in set(have) - set(wanted):
            deletes.setdefault(user_id, []).append(lid)
    for user_id in set(existing) - set(sets):          # nobody's search matches anything any more
        deletes.setdefault(user_id, []).extend(existing[user_id])
    written = client.upsert("user_matches", upserts, on_conflict="user_id,listing_id") if upserts else 0
    for user_id, ids in deletes.items():
        for i in range(0, len(ids), 200):
            chunk = ids[i:i + 200]
            client.delete("user_matches", {"user_id": f"eq.{user_id}",
                                           "listing_id": "in.(" + ",".join(str(x) for x in chunk) + ")"})
    return written + sum(len(v) for v in deletes.values())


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
    report.pushed["market_index"] = _push_market_index(client, report)
    report.pushed["agency_behavior"] = _push_agency_behavior(client, report)
    report.pushed["site_run_metrics"] = _push_site_run_metrics(client, report)
    report.pushed["fx_latest"] = _push_fx(client, report)
    owner = owner_id(client, report)
    if owner:
        # The database needs to know who runs the laptop: that person is an admin (Issue #162).
        client.upsert("sync_meta", [_row(key="owner_id", value=owner, updated_at=started)], on_conflict="key")
        report.pushed["triage"] = client.upsert(
            "triage", triage_rows(_get("triage_pushed_at"), owner), on_conflict="listing_id,user_id")
    criteria_ok = owner is not None
    try:
        if owner:
            report.pushed["criteria"] = client.upsert(
                "search_criteria", criteria_rows(_get("criteria_pushed_at"), owner))
            _prune_criteria(client, owner)
    except CloudError as exc:
        # Most likely the cloud has not had supabase/migrations/20261004000000_search_criteria.sql
        # applied yet. Everything else must still sync, and the criteria are retried next time.
        criteria_ok = False
        report.warnings.append(f"search criteria not pushed ({exc})")
    sets = user_match_sets(client, report)
    report.pushed["user_matches"] = push_user_matches(client, report, sets)
    if sets is not None and owner:
        report.pushed["digests"] = send_digests(client, report, sets, owner)
    report.pushed["candidates"] = publish_candidates(client)
    report.pushed["proposals"] = push_proposals(client)
    client.upsert("sync_meta", [_row(key="last_push_at", value=started.isoformat(),
                                     updated_at=started)], on_conflict="key")
    # Which version pushed this (the viewer compares it with its own, Issue #180).
    where = "hosted" if os.environ.get("GITHUB_ACTIONS") == "true" else "laptop"
    client.upsert("sync_meta", [_row(key="app_version", value=json.dumps({**get_version(), "where": where}),
                                     updated_at=started)], on_conflict="key")
    _set("prices_pushed_at", started)
    if owner:
        _set("triage_pushed_at", started)
    if criteria_ok:
        _set("criteria_pushed_at", started)
    return report


# -- pull ---------------------------------------------------------------------

def pull_triage(client, report=None):
    """Apply web-side triage that is newer than the local state."""
    report = report or SyncReport()
    owner = owner_id(client, report)
    if not owner:
        return report
    since = _get("triage_pulled_at")
    params = {"select": "listing_id,seen,dismissed_at,note,updated_at", "order": "updated_at.asc",
              "user_id": f"eq.{owner}"}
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


def _criteria_values(row):
    """Local field values from a cloud row, tolerant of anything the web could send."""
    def number(v):
        return None if v is None else Decimal(str(v))

    def count(v):
        return None if v is None else int(v)

    def words(v):
        return [str(w).strip() for w in (v or []) if w is not None and str(w).strip()]

    operation = row.get("operation_type")
    currency = row.get("price_currency")
    return {
        "name": (str(row.get("name") or "").strip() or "My search")[:120],
        "enabled": bool(row.get("enabled")),
        "neighborhoods": words(row.get("neighborhoods")),
        "operation_type": operation if operation in Operation.values else Operation.SALE,
        "price_currency": currency if currency in Currency.values else Currency.USD,
        "price_min": number(row.get("price_min")), "price_max": number(row.get("price_max")),
        "m2_min": number(row.get("m2_min")), "m2_max": number(row.get("m2_max")),
        "property_types": words(row.get("property_types")),
        "rooms_min": count(row.get("rooms_min")), "rooms_max": count(row.get("rooms_max")),
    }


def pull_criteria(client, report=None):
    """Apply the web's edits to the search criteria (Issue #110). The newer edit wins; a search
    created on the web (negative id) is imported once under a real local id and its cloud row is
    removed (the next push publishes it under that id); a web delete removes the local search."""
    report = report or SyncReport()
    owner = owner_id(client, report)
    if not owner:
        return report
    try:
        rows = client.select("search_criteria", {"select": "*", "order": "updated_at.asc",
                                                 "user_id": f"eq.{owner}"})
    except CloudError as exc:   # table not there yet: skip, the rest of the sync still runs
        report.warnings.append(f"search criteria not pulled ({exc})")
        return report
    for row in rows:
        rid = row["id"]
        updated = parse_datetime(row["updated_at"])
        if rid < 0:
            if not row.get("deleted"):
                SearchCriteria(**_criteria_values(row)).save()
                report.imported_criteria += 1
            client.delete("search_criteria", {"id": f"eq.{rid}"})
            continue
        local = SearchCriteria.objects.filter(pk=rid).first()
        if row.get("deleted"):
            if local is not None:
                local.delete()
                report.applied_criteria += 1
            client.delete("search_criteria", {"id": f"eq.{rid}"})
            continue
        if local is None or local.updated_at >= updated:
            continue  # deleted on the laptop (push prunes the cloud row), or the laptop edited later
        SearchCriteria.objects.filter(pk=rid).update(**_criteria_values(row), updated_at=updated)
        report.applied_criteria += 1
    return report


# Live searches a person may have in the cloud (the same number the database enforces).
MAX_SEARCHES_PER_USER = 10


def other_users_searches(client, report=None):
    """Everyone else's enabled searches, read from the cloud (they live only there; the local SQLite
    searches are the owner's): ``{user_id: [SearchCriteria, ...]}`` as unsaved instances, each carrying
    its cloud id in ``.cloud_id``. A row the tolerant parser cannot read, or past the per-person cap, is
    skipped with a warning (never a crash); soft-deleted rows are removed for good."""
    report = report or SyncReport()
    owner = owner_id(client, report)
    if not owner:
        return {}
    try:
        rows = client.select("search_criteria", {"select": "*", "order": "id.asc", "user_id": f"neq.{owner}"})
    except CloudError as exc:
        report.warnings.append(f"other people's searches not read ({exc})")
        return {}
    found, purge = {}, []
    for row in rows:
        if row.get("deleted"):
            purge.append(row["id"])
            continue
        if not row.get("enabled"):
            continue
        mine = found.setdefault(row["user_id"], [])
        if len(mine) >= MAX_SEARCHES_PER_USER:
            report.warnings.append(f"search {row['id']} of {row['user_id']} ignored (over {MAX_SEARCHES_PER_USER})")
            continue
        try:
            criteria = SearchCriteria(**_criteria_values(row))
        except (ValueError, TypeError, ArithmeticError) as exc:
            report.warnings.append(f"search {row['id']} of {row['user_id']} ignored ({exc})")
            continue
        criteria.cloud_id = row["id"]
        mine.append(criteria)
    if purge:
        client.delete("search_criteria", {"id": "in.(" + ",".join(str(i) for i in purge) + ")"})
    return found


def pull(client, report=None):
    """Everything the web wrote: triage, the search criteria, then decisions on repair proposals."""
    report = pull_triage(client, report)
    pull_criteria(client, report)
    report.repairs = pull_proposal_decisions(client)
    return report


def sync(client):
    """Pull first (so web edits aren't overwritten), then push."""
    return push(client, pull(client))
