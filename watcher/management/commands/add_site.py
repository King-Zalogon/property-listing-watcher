"""Onboard a new site: detect platform, propose a SiteConfig, dry-run it live
(zero DB writes) so the user can validate parsing, then optionally persist the
Site + SiteConfig **disabled** for review.

    python manage.py add_site https://elitepropiedades.com.ar/        # dry-run
    python manage.py add_site https://elitepropiedades.com.ar/ --save # persist (disabled)
"""
import re

from django.core.management.base import BaseCommand, CommandError

from watcher.fetch.fetcher import SiteClient, build_fetcher
from watcher.models import Platform, Site, SiteConfig, SiteHealth
from watcher.platforms.detector import detect_platform
from watcher.platforms.generic import GenericConfigAdapter
from watcher.platforms.pixel import PixelAdapter
from watcher.platforms.presets import preset_for
from watcher.platforms.tokko import TokkoAdapter


class Command(BaseCommand):
    help = "Detect a site's platform, dry-run a proposed config, optionally persist it disabled."

    def add_arguments(self, parser):
        parser.add_argument("base_url")
        parser.add_argument("--name", help="Site name (defaults to the host).")
        parser.add_argument("--save", action="store_true", help="Persist Site+SiteConfig (disabled).")

    def handle(self, *args, **options):
        base_url = options["base_url"].rstrip("/")
        if Site.objects.filter(base_url__in=(base_url, base_url + "/")).exists():
            raise CommandError(f"A site with base_url {base_url} already exists.")

        host = re.sub(r"^https?://(www\.)?", "", base_url).split("/")[0]
        name = options["name"] or host

        fetcher = build_fetcher()
        try:
            # Transient (unsaved) Site -> robots respected, but no DB writes.
            site = Site(name=name, base_url=base_url, platform=Platform.OTHER)
            client = SiteClient(fetcher, site)
            resp = client.get(base_url)
            if resp.status_code != 200:
                raise CommandError(f"Homepage returned HTTP {resp.status_code}")
            platform = detect_platform(resp.text)
            site.platform = platform
            self.stdout.write(self.style.SUCCESS(f"platform={platform}"))

            spec = preset_for(platform)
            adapter, used_user_id = self._build_adapter(site, client, platform, spec, resp.text)
            if adapter is None:
                self._report_unsupported(platform, resp.text)
                return

            result = adapter.crawl()
            self._print_dry_run(result)

            if options["save"]:
                self._persist(site, spec, platform, used_user_id)
            else:
                self.stdout.write("\nDry-run only (no DB writes). Re-run with --save to persist (disabled).")
        finally:
            fetcher.close()

    def _build_adapter(self, site, client, platform, spec, html):
        used_user_id = None
        if spec is not None:
            return GenericConfigAdapter(site, client, spec=spec), used_user_id
        if platform == Platform.TOKKO:
            return TokkoAdapter(site, client), used_user_id
        if platform == Platform.PIXEL:
            m = re.search(r"user_id=(\d+)", html)
            if not m:
                return None, used_user_id
            used_user_id = m.group(1)
            site.site_config = {"user_id": used_user_id}
            return PixelAdapter(site, client), used_user_id
        return None, used_user_id

    def _report_unsupported(self, platform, html):
        has_jsonld = "application/ld+json" in html
        has_wp_rest = "/wp-json/" in html
        self.stdout.write(self.style.WARNING(
            f"No preset for platform '{platform}'. Onboarding ladder next steps:"
        ))
        self.stdout.write(f"  - JSON-LD present on homepage: {has_jsonld}")
        self.stdout.write(f"  - WordPress REST hint present: {has_wp_rest}")
        self.stdout.write(
            "  - If structured data exists, author a 'structured' SiteConfig; else use "
            "wrapper induction (watcher.onboarding.induction) from an example page, "
            "the local-LLM proposer (watcher.onboarding.llm), or hand-author selectors."
        )

    def _print_dry_run(self, result):
        if result.anomaly:
            self.stdout.write(self.style.ERROR(f"Parse anomaly: {result.note}"))
            return
        self.stdout.write(self.style.SUCCESS(
            f"enumerated={len(result.listings)} pages={result.pages_fetched} complete={result.complete}"
        ))
        for pl in result.listings[:8]:
            price = f"{pl.native_currency} {pl.native_price}" if pl.native_price else "—"
            m2 = f"{pl.covered_m2 or pl.total_m2 or '—'} {pl.surface_kind}"
            self.stdout.write(
                f"  [{pl.publication_id}] {pl.operation_type} | {price} | {pl.property_type} | "
                f"{pl.neighborhood} | {m2} | rooms={pl.rooms}\n      {pl.canonical_url}"
            )
        if result.note:
            self.stdout.write(f"  note: {result.note}")

    def _persist(self, site, spec, platform, used_user_id):
        site.enabled = False  # new sites stay disabled until reviewed
        if used_user_id:
            site.site_config = {"user_id": used_user_id}
        site.save()
        SiteHealth.objects.get_or_create(site=site)
        if spec is not None:
            SiteConfig.objects.create(
                site=site,
                source_type=spec.get("source_type", SiteConfig.SourceType.SELECTORS),
                selector_origin=SiteConfig.Origin.PRESET,
                spec=spec,
            )
        self.stdout.write(self.style.SUCCESS(
            f"\nSaved '{site.name}' DISABLED. Review in admin, then set enabled=True to crawl."
        ))
