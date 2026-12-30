"""Orchestration entrypoint — the target for Windows Task Scheduler.

Fetches the FX rate once, ingests each enabled (non-paused) site, runs cross-site
duplicate detection, and prints a run summary.
"""
import argparse

from django.core.management.base import BaseCommand
from django.utils import timezone

from watcher.fetch.fetcher import build_fetcher
from watcher.geo import gazetteer
from watcher.job_limits import JOB_INTERVAL
from watcher.models import Site, SiteHealth, WatchRun
from watcher.platforms.lobo import BASE as LOBO_BASE
from watcher.services import crawl_lock, preflight
from watcher.services.alerts import run_alerts
from watcher.services.config_repair import (
    apply_proposal,
    needs_repair,
    proactive_repair_due,
    propose_repair,
    safe_to_auto_apply,
)
from watcher.services.currency import fetch_fx_rate
from watcher.services.dedup import find_duplicate_candidates
from watcher.services.health_alerts import run_operational_alerts
from watcher.services.ingest import RunReport, ingest_site
from watcher.services.lobo import register_approved_lobo
from watcher.services.push_alerts import run_push_alerts
from watcher.services.run_log import finish_run, record_site, record_skipped, start_run
from watcher.services.site_retry import abort_retry, begin_retry, due_for_retry, finish_retry


class Command(BaseCommand):
    help = "Crawl enabled sites, record observations, detect changes/delistings."

    def add_arguments(self, parser):
        parser.add_argument("--full-catalog", action="store_true", help="Ignore staging and conditional GETs.")
        parser.add_argument("--site", help="Limit to one site by name (substring).")
        parser.add_argument(
            "--no-fx", action="store_true", help="Skip FX fetch (ARS not converted)."
        )
        parser.add_argument(
            "--force-paused",
            action="store_true",
            help="Also run sites currently paused by a parse anomaly.",
        )
        parser.add_argument(
            "--no-repair", action="store_true",
            help="Don't look for replacement configs for paused sites.",
        )
        parser.add_argument(
            "--no-alerts", action="store_true", help="Skip sending notifications this run."
        )
        parser.add_argument(
            "--trigger", choices=WatchRun.Trigger.values, default=WatchRun.Trigger.CLI,
            help="Recorded in run history (scheduled_run.bat passes 'scheduled').",
        )
        parser.add_argument(
            "--manual-request-id", type=int, help=argparse.SUPPRESS,
        )

    def handle(self, *args, **options):
        preflight.require_migrated()
        # Cross-process politeness lock (Issue #58). Taken before start_run so a
        # refused run leaves no dangling WatchRun. Scheduled runs wait for an
        # in-flight manual crawl, then skip; interactive ones fail fast (exit 75).
        scheduled = options["trigger"] == WatchRun.Trigger.SCHEDULED
        try:
            with crawl_lock.hold("run_watch", wait=crawl_lock.SCHEDULED_WAIT_SECONDS if scheduled else 0):
                self._locked(options)
        except crawl_lock.CrawlBusy as exc:
            if scheduled:
                self.stdout.write(self.style.WARNING(f"{exc} Skipping this scheduled crawl."))
                return
            crawl_lock.busy_exit(self, exc)

    def _locked(self, options):
        # Every invocation is recorded (WatchRun + per-site SiteRun) so the UI
        # can show run history / "last checked" without parsing this output.
        run = start_run(trigger=options["trigger"], site_filter=options["site"])
        if options.get("manual_request_id"):
            from watcher.models import ManualRunRequest

            ManualRunRequest.objects.filter(
                pk=options["manual_request_id"],
                status=ManualRunRequest.Status.RUNNING,
            ).update(watch_run=run)
        try:
            self._handle(run, options)
        except BaseException as exc:  # incl. KeyboardInterrupt: never leave a run "running"
            finish_run(run, error=f"{type(exc).__name__}: {exc}")
            raise

    def _handle(self, run, options):
        fx = None if options["no_fx"] else fetch_fx_rate()
        if fx is None and not options["no_fx"]:
            self.stdout.write(self.style.WARNING("FX rate unavailable; ARS not converted this run."))
        elif fx:
            stale = " (stale)" if fx.stale else ""
            self.stdout.write(f"FX: 1 USD = {fx.rate} ARS [{fx.source}{stale}]")
            run.fx_rate, run.fx_source = fx.rate, fx.source
            run.save(update_fields=["fx_rate", "fx_source"])

        register_approved_lobo(options["site"])
        sites = Site.objects.filter(enabled=True).exclude(
            base_url=LOBO_BASE, health__last_run_at__gt=timezone.now() - JOB_INTERVAL,
        )
        if options["site"]:
            sites = sites.filter(name__icontains=options["site"])
        sites = list(sites)
        run.sites_total = len(sites)
        run.save(update_fields=["sites_total"])

        reports = []
        # ONE fetcher for the whole run: its >=5s throttle then spans every
        # request across ALL sites, not just within one site's pagination. This
        # keeps requests to a shared third-party backend (e.g. Xintel's
        # xintelapi.com.ar, used by multiple agencies) >=5s apart at the
        # boundary between two agencies too — the hard cross-agency rule.
        fetcher = build_fetcher()
        fetcher.watch_run_id = run.pk
        fetcher.full_catalog = options.get("full_catalog", False)
        try:
            for site in sites:
                run.current_site = site.name
                run.current_site_started_at = timezone.now()
                run.save(update_fields=["current_site", "current_site_started_at"])
                health = SiteHealth.objects.filter(site=site).first()
                snapshot = None
                if health and health.paused and not options["force_paused"]:
                    if not due_for_retry(health):
                        self.stdout.write(
                            self.style.WARNING(f"[{site.name}] paused (anomaly) — skipping. Use --force-paused.")
                        )
                        record_skipped(run, site)
                        run.current_site = ""
                        run.current_site_started_at = None
                        run.save(update_fields=["current_site", "current_site_started_at"])
                        continue
                    self.stdout.write(
                        self.style.NOTICE(f"[{site.name}] paused by an anomaly: retrying it on probation."))
                    snapshot = begin_retry(site)
                if site.base_url == LOBO_BASE:
                    # Reserve the interval even if robots or the network abort ingest.
                    SiteHealth.objects.update_or_create(site=site, defaults={"last_run_at": timezone.now()})
                try:
                    report = self._run_one(site, fx, fetcher)
                    if snapshot is not None and finish_retry(site, snapshot, report):
                        self.stdout.write(
                            self.style.SUCCESS(f"[{site.name}] resumed after a retry (on probation)."))
                except Exception as exc:  # crash -> capture for an operational alert, keep going
                    report = RunReport(site=site)
                    report.error = f"{type(exc).__name__}: {exc}"
                    self.stdout.write(self.style.ERROR(f"[{site.name}] RUN FAILED: {report.error}"))
                    if snapshot is not None:
                        abort_retry(site, snapshot, note=f"retry failed: {report.error}")
                if report is not None:
                    reports.append(report)
                    record_site(run, report)
                run.current_site = ""
                run.current_site_started_at = None
                run.save(update_fields=["current_site", "current_site_started_at"])
            if not options["no_repair"]:
                self._repair(sites, fetcher)
        finally:
            fetcher.close()

        barrios = gazetteer.infer_all()   # before alerts: an inferred barrio can make a match (#224)
        if barrios["inferred"] or barrios["cleared"]:
            self.stdout.write(f"barrios inferred from the street block: {barrios['inferred']} new, "
                              f"{barrios['cleared']} cleared")
        created = find_duplicate_candidates()
        if created:
            self.stdout.write(self.style.WARNING(f"{len(created)} new duplicate flag(s) pending review."))

        sent = ops = 0
        if not options["no_alerts"]:
            pushed = run_push_alerts(reports)   # the instant channel first (Issue #239; off unless PW_PUSH)
            if pushed:
                self.stdout.write(self.style.SUCCESS(f"push alerts sent: {pushed}"))
            sent = run_alerts(reports)
            self.stdout.write(self.style.SUCCESS(f"match alerts sent: {sent}") if sent
                              else "match alerts: nothing new")
            ops = run_operational_alerts(reports, fx)
            self.stdout.write(self.style.WARNING(f"health alerts sent: {ops}") if ops
                              else "health alerts: no change")
        finish_run(run, new_duplicate_flags=len(created), match_alerts=sent, health_alerts=ops)

    def _repair(self, sites, fetcher):
        """Paused or stale sites: look for a replacement config (same fetcher, so the politeness gap
        holds). A proposal that passes the objective gates is applied (the site resumes on probation);
        any other waits for the owner (Issue #131)."""
        for site in sites:
            if site.base_url == LOBO_BASE:
                continue  # HTML repair cannot replace a script-backed catalog.
            broken = needs_repair(site)
            if not broken and not proactive_repair_due(site):
                continue
            try:
                proposal, msg = propose_repair(site, fetcher, proactive=not broken)
            except Exception as exc:  # a failed repair attempt never fails the run
                proposal, msg = None, f"{type(exc).__name__}: {exc}"
            style = self.style.WARNING if proposal else self.style.NOTICE
            self.stdout.write(style(f"[{site.name}] repair: {msg}"))
            if proposal and safe_to_auto_apply(proposal):
                self.stdout.write(self.style.SUCCESS(f"[{site.name}] repair: {apply_proposal(proposal)} (automatic)"))

    def _run_one(self, site, fx, fetcher):
        report = ingest_site(site, fx=fx, fetcher=fetcher)
        if report.anomaly:
            self.stdout.write(
                self.style.ERROR(f"[{site.name}] PARSE ANOMALY — site paused. {report.note}")
            )
            return report

        self.stdout.write(self.style.SUCCESS(
            f"[{site.name}] pages={report.pages_fetched} seen={report.seen} "
            f"new={len(report.new_listings)} reactivated={len(report.reactivated)} "
            f"price_changes={len(report.price_changes)} delisted={len(report.delisted)} "
            f"complete={report.complete} quality={report.quality_verdict}"
        ))
        if report.timed_out:
            self.stdout.write(self.style.WARNING(
                f"    site budget reached after {report.duration_seconds:.1f}s; "
                f"requests={report.requests_attempted} retries={report.retry_count}; "
                "delisting skipped"
            ))
        if report.attribute_coverage:
            coverage = "; ".join(
                f"{name}={item['present']}/{item['total']}"
                + (f" ({item['percent']:.0f}%)" if item["percent"] is not None else "")
                for name, item in report.attribute_coverage.items()
            )
            self.stdout.write(f"    attribute coverage: {coverage}")
        for ch in report.price_changes:
            pct = f"{ch.pct:+.1f}%" if ch.pct is not None else "n/a"
            self.stdout.write(
                f"    price {ch.direction}: {ch.currency} {ch.old_price} -> {ch.new_price} "
                f"({pct}) [listing {ch.listing_id}]"
            )
        for listing in report.delisted:
            self.stdout.write(f"    delisted: {listing.publication_id} {listing.address_block}")
        if report.note:
            self.stdout.write(f"    note: {report.note}")
        return report
