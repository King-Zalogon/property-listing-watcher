"""Enable the sites that were saved disabled and never ran, if they pass the quality gates.

    python manage.py activate_sites            # crawl each candidate once, enable the ones that pass
    python manage.py activate_sites --dry-run  # same crawl, change nothing

Older onboarding saved new sites disabled and waited for a human to enable them in the admin
(Issue #108 removes that step). This applies the same objective gates the batch/add_site
commands use now (services/site_quality): enumeration complete, plausible prices, links on the
site's own host, a location on most listings. A site that passes is enabled; a config-driven
one starts on probation (its first runs are re-checked and its alerts held). A site that fails
stays disabled and the reasons are printed. Sites that already ran once are left alone: a
disabled site that has history was disabled on purpose.

Politeness is the crawl's: robots.txt, the shared >=5 s gap, one crawl at a time (crawl lock).
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from watcher.fetch.fetcher import SiteClient, build_fetcher
from watcher.management.commands.add_site import Command as AddSiteCommand
from watcher.models import Platform, Site, SiteHealth
from watcher.platforms.registry import platform_for_spec, resolve_adapter, resolve_onboarding_spec
from watcher.services import crawl_lock, preflight, site_quality
from watcher.services.ingest import build_adapter
from watcher.services.site_config import store_site_config


class Command(BaseCommand):
    help = "Enable disabled, never-run sites that pass the objective quality gates (on probation if config-driven)."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Crawl and report, but enable nothing.")

    def handle(self, *args, **options):
        preflight.require_migrated()
        sites = list(Site.objects.filter(enabled=False, health__last_run_at__isnull=True).order_by("id"))
        if not sites:
            self.stdout.write("No disabled sites waiting for activation.")
            return
        try:
            with crawl_lock.hold("activate_sites"):
                self._run(sites, options["dry_run"])
        except crawl_lock.CrawlBusy as exc:
            crawl_lock.busy_exit(self, exc)

    def _run(self, sites, dry_run):
        fetcher = build_fetcher()
        gates = AddSiteCommand()
        enabled = 0
        try:
            for i, site in enumerate(sites, 1):
                self.stdout.write(f"[{i}/{len(sites)}] {site.name} ...")
                self.stdout.flush()
                try:
                    verdict, spec, origin = self._check(site, fetcher, gates)
                except KeyboardInterrupt:
                    self.stdout.write(self.style.WARNING(f"\nInterrupted after {i - 1} of {len(sites)} site(s)."))
                    break
                if verdict is None:
                    enabled += 0 if dry_run else self._enable(site, spec, origin)
                    self.stdout.write(self.style.SUCCESS(
                        "    -> passes the gates" + (" (dry run: not enabled)" if dry_run else ": enabled")))
                else:
                    self.stdout.write(self.style.WARNING(f"    -> stays disabled: {verdict}"))
        finally:
            fetcher.close()
        self.stdout.write(f"\n{enabled} site(s) enabled.")

    def _check(self, site, fetcher, gates):
        """Return (failure, spec, origin); a passing legacy spec is saved on enable."""
        spec = origin = None
        try:
            client = SiteClient(fetcher, site)
            config = getattr(site, "config", None)
            if config is not None:
                spec, origin = config.spec, config.selector_origin
            else:
                spec, origin = resolve_onboarding_spec(site, site.platform)
            if spec is not None:
                site.platform = platform_for_spec(site.platform, origin)
                adapter = resolve_adapter(site, client, spec=spec)
            else:
                adapter = build_adapter(site, client)
            result = adapter.crawl()
        except Exception as exc:
            return f"crawl failed ({type(exc).__name__}: {exc})"[:200], spec, origin
        if result.anomaly:
            return f"parse anomaly: {result.note}", spec, origin
        failures = gates._gate_failures(site.platform, result, site.base_url)
        return ("; ".join(failures) if failures else None), spec, origin

    @staticmethod
    @transaction.atomic
    def _enable(site, spec=None, origin=None):
        site.enabled = True
        site.save(update_fields=["enabled", "platform"])
        store_site_config(site, spec, origin)
        health, _ = SiteHealth.objects.get_or_create(site=site)
        if site.platform == Platform.OTHER or spec is not None or hasattr(site, "config"):
            health.probation_runs_left = site_quality.PROBATION_RUNS
            health.save(update_fields=["probation_runs_left"])
        return 1
