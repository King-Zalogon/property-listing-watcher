"""Run one site end to end: crawl -> upsert Listing -> append Observation ->
detect price changes -> apply delisting (if enumeration complete) -> breakage.
"""
import logging
from dataclasses import dataclass, field
from statistics import median

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .. import logs
from ..fetch import snapshots
from ..fetch.fetcher import CrawlBudgetExceeded, SiteClient, build_fetcher
from ..geo.barrios import canonical_barrio
from ..models import (
    CatalogCommit,
    CatalogStage,
    Currency,
    DetailRefresh,
    Listing,
    ListingStatus,
    Observation,
    SiteHealth,
    SiteRun,
)
from ..normalize import address_block_key, compute_cost_per_m2
from ..platforms import catalog
from ..platforms.attributes import attribute_coverage
from ..platforms.base import Adapter
from ..platforms.canonical import canonicalize
from ..platforms.generic import GenericConfigAdapter
from ..platforms.registry import resolve_adapter
from . import drift, lifecycle, site_quality
from .changes import apply_delisting, detect_price_change
from .run_quality import assess as assess_run_quality


@dataclass
class RunReport:
    site: object
    pages_fetched: int = 0
    seen: int = 0
    new_listings: list = field(default_factory=list)
    reactivated: list = field(default_factory=list)
    reopened: list = field(default_factory=list)  # reserved -> active this run
    restored: list = field(default_factory=list)  # dismissed, but the price dropped
    price_changes: list = field(default_factory=list)
    delisted: list = field(default_factory=list)
    complete: bool = False
    anomaly: bool = False
    error: str = ""  # set by run_watch when the crawl raised (operational alert)
    note: str = ""
    quality_verdict: str = "ok"
    quality_metrics: dict = field(default_factory=dict)
    attribute_coverage: dict = field(default_factory=dict)
    duration_seconds: float = 0.0
    requests_attempted: int = 0
    retry_count: int = 0
    http_error_count: int = 0
    last_progress: str = ""
    timed_out: bool = False


def build_adapter(site, client):
    adapter = resolve_adapter(site, client)
    if adapter is None:
        raise NotImplementedError(
            f"No adapter for platform '{site.platform}' and no SiteConfig present"
        )
    return adapter


def _status_for(availability):
    """Map a card's availability badge to a Listing status.

    Pixel and Lobo expose a badge: Vendido -> delisted, Reservado -> reserved.
    Tokko/RealHomes cards carry no badge (availability == "available"), so those
    listings only ever change status via the N-miss absence rule, never here.
    """
    if availability == "sold":
        return ListingStatus.DELISTED
    if availability == "reserved":
        return ListingStatus.RESERVED
    return ListingStatus.ACTIVE


def _upsert_listing(site, pl):
    """Create/update the Listing; returns (listing, created, prev_status)."""
    now = timezone.now()
    target = _status_for(pl.availability)
    source_agency = pl.source_agency or site.name  # default to the site owner
    listing, created = Listing.objects.get_or_create(
        site=site,
        publication_id=pl.publication_id,
        defaults={
            "canonical_url": pl.canonical_url,
            "operation_type": pl.operation_type,
            "property_type": pl.property_type,
            "property_type_published": pl.property_type_published,
            "neighborhood": canonical_barrio(pl.neighborhood) or pl.neighborhood,
            "neighborhood_published": pl.neighborhood,
            "neighborhood_source": "published" if pl.neighborhood else "",
            "address_block": pl.address_block,
            "address_block_key": address_block_key(pl.address_block),
            "source_agency": source_agency,
            "status": target,
            "first_seen": now,
            "last_seen": now,
        },
    )
    if created:
        return listing, True, None

    prev_status = listing.status
    listing._before = {name: getattr(listing, name) for name in lifecycle.LISTING_FIELDS}   # for the event log
    listing.canonical_url = pl.canonical_url or listing.canonical_url
    listing.operation_type = pl.operation_type or listing.operation_type
    if pl.property_type:
        listing.property_type = pl.property_type
        listing.property_type_published = pl.property_type_published
    if pl.neighborhood:
        # A published neighborhood always wins over an inferred one (Issue #224).
        listing.neighborhood = canonical_barrio(pl.neighborhood) or pl.neighborhood
        listing.neighborhood_published = pl.neighborhood
        listing.neighborhood_source = "published"
    listing.address_block = pl.address_block or listing.address_block
    listing.address_block_key = address_block_key(listing.address_block)
    listing.source_agency = pl.source_agency or listing.source_agency or site.name
    listing.last_seen = now
    # Badge-driven status change (both directions). Returning to active from
    # reserved/delisted clears the absence counter.
    if target != listing.status:
        if target == ListingStatus.ACTIVE and prev_status in (
            ListingStatus.RESERVED, ListingStatus.DELISTED
        ):
            listing.consecutive_misses = 0
        listing.status = target
    listing.save()
    return listing, False, prev_status


def _create_observation(listing, pl, fx):
    obs = Observation(
        listing=listing,
        native_price=pl.native_price,
        native_currency=pl.native_currency,
        covered_m2=pl.covered_m2,
        total_m2=pl.total_m2,
        surface_kind=pl.surface_kind,
        rooms=pl.rooms,
        expensas_ars=getattr(pl, "expensas_ars", None),
        age_years=getattr(pl, "age_years", None),
        a_estrenar=getattr(pl, "a_estrenar", None),
        garage=getattr(pl, "garage", None),
        balcony=getattr(pl, "balcony", None),
        terrace=getattr(pl, "terrace", None),
        floor=getattr(pl, "floor", ""),
        disposition=getattr(pl, "disposition", ""),
        orientation=getattr(pl, "orientation", ""),
        apto_credito=getattr(pl, "apto_credito", None),
        amenities=getattr(pl, "amenities", None),
        bathrooms=getattr(pl, "bathrooms", None),
        main_photo_url=getattr(pl, "main_photo_url", ""),
        attribute_sources=getattr(pl, "attribute_sources", {}),
    )
    if pl.native_currency == Currency.ARS and pl.native_price is not None and fx:
        obs.usd_equivalent = fx.to_usd(pl.native_price)
        obs.fx_rate = fx.rate
        obs.fx_rate_source = fx.source
        obs.fx_rate_date = fx.as_of
        obs.converted = True

    # cost_per_m2 (Prompt #10b): usd_equivalent for ARS-converted listings,
    # native price if already USD; divided by whichever surface match_m2
    # reflects. usd_price/match_m2 are pure properties of the fields set
    # above, so this needs no extra DB round-trip.
    obs.cost_per_m2 = compute_cost_per_m2(obs.usd_price, obs.match_m2)
    obs.save()

    listing.latest_price = pl.native_price
    listing.latest_currency = pl.native_currency or ""
    listing.save(update_fields=["latest_price", "latest_currency"])
    return obs


def _observe_drift(site, telemetry, *, clean):
    """Early warning for a changed page structure (Issue #250); it must never break a run."""
    shape = getattr(telemetry, "entry_shape", None)
    try:
        return drift.observe(site, shape, clean=clean)
    except Exception:  # noqa: BLE001 - bookkeeping only
        logging.getLogger(__name__).exception("drift check failed for %s", site.name)
        return None


def _keep_snapshot(site, telemetry, kind, report):
    """Keep this crawl's scrubbed pages as the site's last good / last failed snapshot (Issue #223). Never raises."""
    if telemetry is None or not telemetry.pages or not settings.WATCHER.get("SNAPSHOTS", True):
        return
    try:
        snapshots.save(site, kind, telemetry.pages, {"note": (report.note or "")[:500], "complete": report.complete})
    except Exception:  # noqa: BLE001 - a diagnostic must never break a run
        logging.getLogger(__name__).exception("could not keep the %s snapshot of %s", kind, site.name)


def ingest_site(site, fetcher=None, fx=None, client=None):
    """Ingest one site; every log record of the crawl carries the site's name (Issue #225)."""
    with logs.bind(site=site.name):
        return _ingest_site(site, fetcher, fx, client)


def _ingest_site(site, fetcher=None, fx=None, client=None):
    """Ingest one site. Pass ``client`` (anything with ``.get(url)``) to bypass
    the real robots-aware fetcher — used by offline tests."""
    report = RunReport(site=site)
    run_id = getattr(fetcher, "watch_run_id", None)
    if run_id:
        receipt = CatalogCommit.objects.filter(site=site, run_id=run_id).first()
        if receipt:
            report.seen, report.complete = receipt.seen, receipt.complete
            report.note = "already committed for this run"
            return report
    health, _ = SiteHealth.objects.get_or_create(site=site)
    health.last_run_at = timezone.now()

    owns_fetcher = client is None and fetcher is None
    if client is None:
        fetcher = fetcher or build_fetcher()
    telemetry = None
    try:
        if client is None and hasattr(fetcher, "crawl_context"):
            with fetcher.crawl_context(
                site, settings.WATCHER["SITE_CRAWL_BUDGET_SECONDS"]
            ) as telemetry:
                client = SiteClient(fetcher, site)
                adapter = build_adapter(site, client)
                result = catalog.walk(adapter) if isinstance(adapter, Adapter) else adapter.crawl()
                telemetry.check_deadline()
                if isinstance(adapter, GenericConfigAdapter):
                    adapter.refresh_details(result)
        else:
            if client is None:
                client = SiteClient(fetcher, site)
            adapter = build_adapter(site, client)
            result = catalog.walk(adapter) if isinstance(adapter, Adapter) else adapter.crawl()
            if isinstance(adapter, GenericConfigAdapter):
                adapter.refresh_details(result)
    except CrawlBudgetExceeded as exc:
        from ..platforms.base import CrawlResult

        result = CrawlResult(
            complete=False, note=str(exc), timed_out=True,
            pages_fetched=telemetry.pages_fetched if telemetry else 0,
        )
    finally:
        if owns_fetcher:
            fetcher.close()

    report.pages_fetched = result.pages_fetched
    report.complete = result.complete
    report.note = result.note
    report.timed_out = getattr(result, "timed_out", False)
    if telemetry is not None:
        report.duration_seconds = round(telemetry.elapsed_seconds, 2)
        report.requests_attempted = telemetry.requests_attempted
        report.retry_count = telemetry.retry_count
        report.http_error_count = telemetry.http_error_count
        report.last_progress = telemetry.last_progress
        report.quality_metrics = {
            "transferred_bytes": telemetry.transferred_bytes,
            "validated_pages": telemetry.validated_pages,
            "requests_attempted": telemetry.requests_attempted,
            "retry_count": telemetry.retry_count,
            "http_errors": telemetry.http_error_count,
            "raw_http_errors": telemetry.http_error_count,
            "absent_robots": telemetry.absent_robots,
            "planned_wait_seconds": round(telemetry.planned_wait_seconds, 2),
            "duration_seconds": report.duration_seconds,
        }
    if report.timed_out:
        report.note = f"site crawl timed out: {report.note}; delisting skipped"
    for pl in result.listings:
        canonicalize(pl)
    report.attribute_coverage = attribute_coverage(result.listings)
    report.seen = sum(pl.has_core_fields() for pl in result.listings)

    # A timeout is an incomplete observation, never evidence that listings
    # disappeared or that a parser is broken (including during probation).
    if report.timed_out:
        _keep_snapshot(site, telemetry, "failed", report)
        health.save(update_fields=["last_run_at"])
        return report

    # Breakage: pause + alert, write nothing (kickstart §6).
    if result.anomaly:
        _observe_drift(site, telemetry, clean=False)
        _keep_snapshot(site, telemetry, "failed", report)
        report.anomaly = True
        health.parse_anomaly = True
        health.expected_fields_present = False
        health.paused = True
        health.note = result.note
        health.save()
        return report

    # SiteRun defaults to insertion order. A late history import is not the latest crawl.
    successful = SiteRun.objects.filter(site=site, outcome=SiteRun.Outcome.OK).order_by("-run__started_at", "-id")
    previous = successful.values_list("seen", flat=True).first()
    history = successful.filter(duration_seconds__gt=0).values_list("duration_seconds", "quality_metrics")[:10]
    successful_durations = [metrics.get("monitored_seconds", seconds) for seconds, metrics in history]
    duration_baseline = median(successful_durations) if successful_durations else None
    quality = assess_run_quality(
        result.listings,
        previous_success_count=previous,
        complete=result.complete,
        max_invalid_rate=settings.WATCHER["QUALITY_MAX_INVALID_RATE"],
        max_duplicate_rate=settings.WATCHER["QUALITY_MAX_DUPLICATE_RATE"],
        max_catalog_drop=settings.WATCHER["QUALITY_MAX_CATALOG_DROP"],
        min_baseline_for_drop=settings.WATCHER["QUALITY_MIN_BASELINE_FOR_DROP"],
        http_errors=report.http_error_count - report.quality_metrics.get("absent_robots", 0),
        planned_wait_seconds=report.quality_metrics.get("planned_wait_seconds", 0),
        requests_attempted=report.requests_attempted,
        retries=report.retry_count,
        duration_seconds=report.duration_seconds,
        duration_median=duration_baseline,
        duration_baseline_count=len(successful_durations),
        max_http_error_rate=settings.WATCHER["QUALITY_MAX_HTTP_ERROR_RATE"],
        max_retry_rate=settings.WATCHER["QUALITY_MAX_RETRY_RATE"],
        max_duration_median_multiple=settings.WATCHER["QUALITY_DURATION_MAX_MEDIAN_MULTIPLE"],
        min_duration_baseline=settings.WATCHER["QUALITY_DURATION_MIN_BASELINE"],
    )
    report.quality_verdict = quality.verdict
    report.quality_metrics.update(quality.metrics)
    drift_row = _observe_drift(site, telemetry, clean=quality.verdict == "ok")
    metrics = quality.metrics
    metric_note = (
        f"quality metrics: {metrics['valid_count']}/{metrics['listing_count']} valid, "
        f"duplicates={metrics['duplicate_count']}, coverage price/area/location/type="
        f"{metrics['price_coverage']:.0%}/{metrics['area_coverage']:.0%}/"
        f"{metrics['location_coverage']:.0%}/{metrics['type_coverage']:.0%}, "
        f"HTTP errors={metrics['http_error_rate']:.0%}, retries={metrics['retry_rate']:.0%}, "
        f"duration={metrics['duration_seconds']:.1f}s"
    )
    if metrics["invalid_count"]:
        parsed = metrics["parsed_coverage"]
        metric_note += (f"; all {metrics['listing_count']} parsed: coverage price/area/location/type="
                        f"{parsed['price']:.0%}/{parsed['area']:.0%}/{parsed['location']:.0%}/{parsed['type']:.0%}")
    report.note = (report.note + " | " if report.note else "") + metric_note
    if drift_row is not None and drift_row.flagged:
        report.note = (report.note + " | " if report.note else "") + f"structure drift: {drift_row.reason}"
    if quality.failures:
        report.note = (report.note + " | " if report.note else "") + (
            f"quality {quality.verdict}: " + "; ".join(quality.failures)
        )
        if quality.samples:
            report.note += "; sample publication IDs: " + ", ".join(quality.samples)

    if quality.verdict == "failed":
        # Fail closed: none of this run's observations, matches, or absence signal
        # may replace the previously published catalog.
        _keep_snapshot(site, telemetry, "failed", report)
        report.anomaly = True
        health.parse_anomaly = True
        health.expected_fields_present = False
        health.paused = True
        health.note = report.note
        health.save()
        return report

    on_probation = health.probation_runs_left > 0
    if on_probation:
        # An auto-enabled site is re-checked against the quality gates before anything it
        # reads is written; a failure is a breakage (pause + alert), like a parse anomaly.
        probation_quality = site_quality.assess(quality.accepted,
                                      site.base_url, min_listings=1)
        if not probation_quality.ok:
            report.anomaly = True
            report.quality_verdict = "failed"
            health.parse_anomaly = True
            health.expected_fields_present = False
            health.paused = True
            health.note = "probation check failed: " + "; ".join(probation_quality.failures)
            health.save()
            return report

    threshold = settings.WATCHER["DELIST_AFTER_MISSES"]
    seen_ids = set()
    with transaction.atomic():
        for pl in quality.accepted:
            seen_ids.add(pl.publication_id)
            listing, created, prev_status = _upsert_listing(site, pl)
            update = getattr(adapter, "detail_updates", {}).get(pl.publication_id)
            if update:
                DetailRefresh.objects.update_or_create(listing=listing, defaults=update)
            old_obs = None if created else listing.observations.first()
            new_obs = _create_observation(listing, pl, fx)
            lifecycle.record_scrape(listing, created=created, previous_status=prev_status,
                                    before=getattr(listing, "_before", {}), new_obs=new_obs, old_obs=old_obs)
            if created:
                report.new_listings.append(listing)
                continue
            if listing.status == ListingStatus.ACTIVE and prev_status == ListingStatus.RESERVED:
                report.reopened.append(listing)  # an opportunity reopening
            elif listing.status == ListingStatus.ACTIVE and prev_status == ListingStatus.DELISTED:
                report.reactivated.append(listing)
            change = detect_price_change(listing)
            if change:
                report.price_changes.append(change)
                # A re-priced listing is worth a fresh look: clear the user's
                # "seen" flag (Prompt #20). Only on a genuine detected price
                # change, never on an unchanged re-scrape.
                if listing.seen:
                    listing.seen = False
                    listing.triage_updated_at = timezone.now()
                    listing.save(update_fields=["seen", "triage_updated_at"])
                if listing.dismissed_at and change.direction == "down":
                    listing.dismissed_at = None
                    listing.triage_updated_at = timezone.now()
                    listing.save(update_fields=["dismissed_at", "triage_updated_at"])
                    report.restored.append(listing)

        report.seen = len(seen_ids)

        # Delisting only on a fully successful enumeration (M1 Change #5).
        if result.complete and quality.verdict == "ok":
            report.delisted = apply_delisting(site, seen_ids, threshold)
            lifecycle.record_delisting(report.delisted)
        elif quality.verdict != "suspect":
            reason = "incomplete enumeration: delisting skipped"
            report.note = (report.note + " | " if report.note else "") + reason

        journal = getattr(adapter, "journal", None)
        if journal and journal.cache and not journal.skipped and result.complete and quality.verdict == "ok":
            journal.cache.commit()
        CatalogStage.objects.filter(site=site).delete()
        if run_id:
            CatalogCommit.objects.create(site=site, run_id=run_id, seen=report.seen, complete=result.complete)
        health.parse_anomaly = False
        health.expected_fields_present = True
        if result.complete and quality.verdict == "ok":
            health.last_success_at = timezone.now()
        if on_probation:
            health.probation_runs_left -= 1
        health.save()

    partial_capture = (journal and journal.skipped) or (telemetry and telemetry.validated_pages)
    if result.complete and quality.verdict == "ok" and not partial_capture:
        _keep_snapshot(site, telemetry, "good", report)
    return report
